#!/usr/bin/env python3
"""Run the plugin's WordPress checks in a throwaway local WordPress.

    python3 qa/run-local.py --wordpress-zip wordpress-7.x.zip [--mariadb-bin DIR] [--keep]

Unpacks WordPress into a temporary folder, starts a private MariaDB on a socket (no network),
installs WordPress at http://127.0.0.1:<free port>, activates this checkout's copy of the plugin
and then runs:

  1. qa/regression.php the way `wp eval-file` would (WP_CLI is defined, nothing is sent anywhere);
  2. HTTP checks against PHP's built-in server: real page requests for what a unit check cannot
     see (the request parser, a second request for the same page).

--keep leaves the site running until Enter is pressed and prints its address, for a look in a
browser. Everything is deleted afterwards. Synthetic reviews only.
"""
import argparse
import os
import pathlib
import re
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
import zipfile

ROOT = pathlib.Path(__file__).resolve().parents[1]
PLUGIN = 'shootcal-testimonials'
SKIP = {'.git', 'dist', 'qa', 'tools', 'bin', 'node_modules'}


def run(args, **kw):
    done = subprocess.run(args, capture_output=True, timeout=300, **kw)
    if done.returncode:
        raise RuntimeError(done.stdout.decode(errors='replace') + done.stderr.decode(errors='replace'))
    return done.stdout.decode()


def free_port():
    with socket.socket() as s:
        s.bind(('127.0.0.1', 0))
        return s.getsockname()[1]


def start(args, log, **kw):
    # Its own process group, so stop() takes any child with it.
    return subprocess.Popen(args, stdout=log, stderr=subprocess.STDOUT, start_new_session=True, **kw)


def stop(process):
    if process and process.poll() is None:
        try:
            os.killpg(process.pid, signal.SIGTERM)
            process.wait(timeout=15)
        except (ProcessLookupError, subprocess.TimeoutExpired):
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass


def get(url):
    request = urllib.request.Request(url, headers={'Accept': 'text/html'})
    with urllib.request.urlopen(request, timeout=30) as response:
        return response.status, response.read().decode('utf-8', errors='replace')


CHECKS = 0


def check(ok, what):
    global CHECKS
    if not ok:
        raise AssertionError('FAIL ' + what)
    CHECKS += 1
    print('PASS ' + what)


def http_checks(base):
    section = re.compile(r'<section id="([^"]+)" class="sct-section sct-testimonials"')
    next_link = re.compile(r'<a class="sct-pages__next" href="([^"]+)"')

    # (a) The category filter: the page stays the page. The front page is where it used to become a term archive.
    for where, path, home in (('front page', '/', True), ('Reviews page', '/reviews/', False)):
        status, page = get(base + path + '?shootcal_testimonials_category=weddings')
        body = re.search(r'<body[^>]*class="([^"]*)"', page).group(1).split()
        check(status == 200 and 'page' in body and ('home' in body) is home and 'archive' not in body
              and not any(c.startswith('tax-') for c in body),
              f'the filtered {where} is still that page (body classes: page, no archive or tax-)')
        cards = re.findall(r'class="sct-testimonial__name"[^>]*>([^<]+)<', page)
        check(cards and all(name.startswith('Wedding') for name in cards), f'the filter on the {where} shows only that category\'s reviews')
        links = [href.split('"')[0].replace('&#038;', '&').replace('&amp;', '&') for href in
                 re.findall(r'<nav class="sct-filter__options"[^>]*>(.*?)</nav>', page, re.S)[0].split('href="')[1:]]
        check(len(links) >= 3 and all(href.startswith(base + path + '?shootcal_testimonials_category') for href in links),
              f'the filter\'s links go back to the {where}')

    # (c) View more: the follow-up request finds the same list, whatever else numbered itself first.
    _, first = get(base + '/reviews/')
    first_id = section.search(first).group(1)
    target = next_link.search(first).group(1).replace('&#038;', '&').replace('&amp;', '&')
    check(target.endswith('#' + first_id), 'the next page link names the list it continues')
    for bump in (0, 5):
        _, following = get(target.split('#')[0] + ('&qa_bump=%d' % bump if bump else ''))
        check(section.search(following).group(1) == first_id,
              'the next page has the same list id' + (' when other code used wp_unique_id() %d times first' % bump if bump else ''))
        check(re.search(r'<dialog class="sct-dialog" id="%s-dialog-\d+"' % re.escape(first_id), following),
              'and its review dialogs carry that id')


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--wordpress-zip', required=True, type=pathlib.Path)
    parser.add_argument('--mariadb-bin', type=pathlib.Path, help='folder with mariadbd and mariadb-install-db')
    parser.add_argument('--keep', action='store_true', help='keep the site running until Enter is pressed')
    args = parser.parse_args()
    found = shutil.which('mariadb-install-db')
    bin_dir = args.mariadb_bin or (pathlib.Path(found).resolve().parent if found else None)
    if bin_dir is None or not (bin_dir / 'mariadbd').exists():
        sys.exit('mariadbd not found: pass --mariadb-bin')
    port = free_port()
    base = f'http://127.0.0.1:{port}'
    database = web = None
    with tempfile.TemporaryDirectory(prefix='sct-qa-') as folder:
        work = pathlib.Path(folder)
        sock, data = work / 'db.sock', work / 'data'
        try:
            run([str(bin_dir / 'mariadb-install-db'), '--no-defaults', f'--datadir={data}',
                 '--auth-root-authentication-method=normal', '--skip-test-db'])
            database = start([str(bin_dir / 'mariadbd'), '--no-defaults', f'--datadir={data}', f'--socket={sock}',
                              '--skip-networking', f'--pid-file={work / "db.pid"}', '--innodb-buffer-pool-size=64M',
                              '--max-connections=16'], (work / 'db.log').open('wb'))
            for _ in range(200):
                if sock.exists():
                    break
                if database.poll() is not None:
                    raise RuntimeError('MariaDB did not start:\n' + (work / 'db.log').read_text()[-2000:])
                time.sleep(.1)
            run([str(bin_dir / 'mariadb'), '--no-defaults', f'--socket={sock}', '--user=root', '-e',
                 'CREATE DATABASE sct_qa CHARACTER SET utf8mb4;'])
            with zipfile.ZipFile(args.wordpress_zip) as archive:
                archive.extractall(work)
            core = work / 'wordpress'
            shutil.copytree(ROOT, core / 'wp-content/plugins' / PLUGIN,
                            ignore=lambda folder, names: [n for n in names if pathlib.Path(folder) == ROOT and n in SKIP])
            mu = core / 'wp-content/mu-plugins'
            mu.mkdir()
            # Stands in for "something else on the page numbered itself first" (a toolbar, another block).
            (mu / 'qa-bump.php').write_text("<?php add_action('wp',static function(){for($i=(int)($_GET['qa_bump']??0);$i>0;--$i)wp_unique_id('qa-');});\n")
            keys = ''.join(f"define('{k}_KEY','{k.lower() * 8}');define('{k}_SALT','{k.lower()[::-1] * 8}');"
                           for k in ('AUTH', 'SECURE_AUTH', 'LOGGED_IN', 'NONCE'))
            (core / 'wp-config.php').write_text(f"""<?php
define('DB_NAME','sct_qa');define('DB_USER','root');define('DB_PASSWORD','');define('DB_HOST','localhost:{sock}');
define('DB_CHARSET','utf8mb4');define('DB_COLLATE','');$table_prefix='qa_';
define('WP_HTTP_BLOCK_EXTERNAL',true);define('DISABLE_WP_CRON',true);define('AUTOMATIC_UPDATER_DISABLED',true);
define('WP_DEBUG',true);define('WP_DEBUG_DISPLAY',false);define('WP_DEBUG_LOG','{work / 'debug.log'}');
{keys}
if(!defined('ABSPATH'))define('ABSPATH',__DIR__.'/');require ABSPATH.'wp-settings.php';
""")
            (work / 'install.php').write_text(f"""<?php
define('WP_INSTALLING',true);require '{core}/wp-load.php';require_once ABSPATH.'wp-admin/includes/upgrade.php';
wp_install('Testimonials QA','qa-admin','admin@qa.invalid',false,'',str_repeat('a',24));
update_option('siteurl','{base}');update_option('home','{base}');update_option('permalink_structure','/%postname%/');
update_option('active_plugins',['{PLUGIN}/{PLUGIN}.php']);
""")
            run(['php', str(work / 'install.php')])
            # wp eval-file, without WP-CLI: the script sees WP_CLI and $args and runs after WordPress loaded.
            (work / 'eval-file.php').write_text(f"""<?php
define('WP_CLI',true);$_SERVER['HTTP_HOST']='127.0.0.1:{port}';$_SERVER['REQUEST_METHOD']='GET';
require '{core}/wp-load.php';$args=array_slice($argv,2);require $argv[1];
""")
            (work / 'seed.php').write_text("""<?php
flush_rewrite_rules();
foreach(['weddings'=>'Weddings','families'=>'Families','portraits'=>'Portraits'] as $slug=>$name)wp_insert_term($name,ShootCalTestimonials\\TAXONOMY,['slug'=>$slug]);
$n=0;foreach(['weddings'=>'Wedding','families'=>'Family','portraits'=>'Portrait'] as $slug=>$label)for($i=1;$i<=4;++$i){
 $id=wp_insert_post(['post_type'=>'shootcal_testimonial','post_status'=>'publish','post_title'=>$label.' Client '.$i,'post_content'=>'A synthetic review, number '.$i.', long enough to be a card.','post_date'=>gmdate('Y-m-d H:i:s',time()-3600*(++$n))]);
 wp_set_object_terms($id,$slug,ShootCalTestimonials\\TAXONOMY);}
wp_insert_post(['post_type'=>'page','post_status'=>'publish','post_title'=>'Reviews','post_name'=>'reviews','post_content'=>'[shootcal_testimonials filter="show" more="show" count="2" total="4"]']);
$home=wp_insert_post(['post_type'=>'page','post_status'=>'publish','post_title'=>'Home','post_name'=>'home','post_content'=>'[shootcal_testimonials filter="show" count="6"]']);
update_option('show_on_front','page');update_option('page_on_front',$home);
""")
            run(['php', str(work / 'eval-file.php'), str(work / 'seed.php')])
            print(run(['php', str(work / 'eval-file.php'), str(ROOT / 'qa/regression.php')]), end='')
            web = start(['php', '-S', f'127.0.0.1:{port}', '-t', str(core)], (work / 'web.log').open('wb'))
            for _ in range(100):
                try:
                    get(base + '/')
                    break
                except OSError:
                    time.sleep(.1)
            http_checks(base)
            log = work / 'debug.log'
            notices = [line for line in (log.read_text().splitlines() if log.exists() else [])
                       if PLUGIN in line and re.search(r'PHP (Fatal|Parse|Warning|Deprecated|Notice)', line)]
            check(not notices, 'no PHP error, warning or notice from the plugin' + (': ' + notices[0][:300] if notices else ''))
            print(f'OK {CHECKS} HTTP checks and qa/regression.php passed')
            if args.keep:
                print(f'Site running at {base}/reviews/ (press Enter to stop and delete it)', flush=True)
                sys.stdin.readline()
        finally:
            stop(web)
            stop(database)


if __name__ == '__main__':
    try:
        main()
    except (AssertionError, RuntimeError) as error:
        print(str(error)[-4000:], file=sys.stderr)
        sys.exit(1)
