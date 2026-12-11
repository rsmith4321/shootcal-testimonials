<?php
/**
 * Frontend assets.
 *
 * The stylesheet is enqueued only on requests that actually render the shortcode,
 * and the script whenever review dialogs are in use. PhotoSwipe CSS is list-only and
 * its JavaScript module loads only when a review is opened.
 *
 * @package ShootCalTestimonials
 */

declare( strict_types=1 );

namespace ShootCalTestimonials;

defined( 'ABSPATH' ) || exit;

/**
 * Registers and conditionally enqueues assets.
 */
class Assets {

	/**
	 * Whether a shortcode rendered during this request.
	 */
	private bool $used = false;

	/**
	 * Whether any rendered shortcode asked for View more.
	 */
	private bool $needs_script = false;

	/**
	 * Hook registration.
	 */
	public function register(): void {
		add_action( 'template_redirect', array( $this, 'protect_form_cache' ) );
		add_action( 'wp_enqueue_scripts', array( $this, 'enqueue_known_content' ) );
		add_action( 'shootcal_testimonials_rendered', array( $this, 'note_usage' ), 10, 2 );
		add_action( 'wp_footer', array( $this, 'enqueue' ), 1 );
	}

	/** Submission nonces and one-time notices must not be shared through page caches. */
	public function protect_form_cache(): void {
		$post = get_queried_object();
		if ( $post instanceof \WP_Post && $this->content_has_form( $post->post_content ) ) {
			// phpcs:ignore WordPress.NamingConventions.PrefixAllGlobals.NonPrefixedConstantFound -- WordPress cache-control contract.
			if ( ! defined( 'DONOTCACHEPAGE' ) ) { define( 'DONOTCACHEPAGE', true ); }
			nocache_headers();
		}
	}

	/** Follow nested blocks and referenced patterns using the same form discovery for cache and assets. */
	private function content_has_form( string $content, array $seen = array(), bool $dialog_only = false ): bool {
		if ( has_shortcode( $content, Form::SHORTCODE ) ) {
			if ( ! $dialog_only ) { return true; }
			preg_match_all( '/' . get_shortcode_regex( array( Form::SHORTCODE ) ) . '/', $content, $matches, PREG_SET_ORDER );
			foreach ( $matches as $match ) {
				$attributes = shortcode_parse_atts( $match[3] );
				if ( ! ( '[' === $match[1] && ']' === $match[6] ) && 'dialog' === ( $attributes['mode'] ?? '' ) ) { return true; }
			}
		}
		if ( ! $dialog_only && has_block( 'shootcal/testimonial-form', $content ) ) { return true; }
		if ( ! has_block( 'shootcal/testimonial-form', $content ) && ! has_block( 'core/block', $content ) ) { return false; }
		foreach ( parse_blocks( $content ) as $block ) {
			if ( $this->block_has_form( $block, $seen, $dialog_only ) ) { return true; }
		}
		return false;
	}

	/** @param array<string,mixed> $block Parsed block tree node. */
	private function block_has_form( array $block, array $seen, bool $dialog_only ): bool {
		$name = $block['blockName'] ?? '';
		if ( 'shootcal/testimonial-form' === $name && ( ! $dialog_only || 'dialog' === ( $block['attrs']['mode'] ?? '' ) ) ) {
			return true;
		}
		if ( 'core/block' === $name ) {
			$ref = (int) ( $block['attrs']['ref'] ?? 0 );
			if ( $ref > 0 && ! isset( $seen[ $ref ] ) ) {
				$seen[ $ref ] = true;
				$pattern = get_post( $ref );
				if ( $pattern instanceof \WP_Post && 'wp_block' === $pattern->post_type && $this->content_has_form( $pattern->post_content, $seen, $dialog_only ) ) { return true; }
			}
		}
		foreach ( $block['innerBlocks'] ?? array() as $inner ) {
			if ( $this->block_has_form( $inner, $seen, $dialog_only ) ) { return true; }
		}
		return false;
	}

	/** Enqueue before the head only when the current authored content needs these assets. */
	public function enqueue_known_content(): void {
		$post = get_post();
		if ( ! $post instanceof \WP_Post ) { return; }
		$content  = $post->post_content;
		$has_list = has_shortcode( $content, 'shootcal_testimonials' ) || has_block( Block::NAME, $content );
		$has_form = $this->content_has_form( $content );
		if ( $has_list || $has_form ) {
			$this->register_assets();
			wp_enqueue_style( SLUG );
			if ( $has_list || $this->content_has_form( $content, array(), true ) ) {
				wp_enqueue_script( SLUG );
			}
			if ( $has_list ) { wp_enqueue_style( SLUG . '-photoswipe' ); }
		}
	}

	/**
	 * Prefer the sibling .min.css / .min.js build when present (unless SCRIPT_DEBUG is on).
	 */
	public static function asset_path( string $relative ): string {
		if ( ! ( defined( 'SCRIPT_DEBUG' ) && \SCRIPT_DEBUG ) ) {
			$min = preg_replace( '/(?<!\.min)\.(css|js)$/', '.min.$1', $relative );
			if ( is_string( $min ) && $min !== $relative && is_file( PLUGIN_DIR . $min ) ) {
				return $min;
			}
		}
		return $relative;
	}

	/**
	 * Register handles without enqueuing them.
	 */
	public function register_assets(): void {
		$css = self::asset_path( 'assets/css/frontend.css' );
		wp_register_style(
			SLUG,
			PLUGIN_URL . $css,
			array(),
			self::version_for( $css )
		);
		$ps_css = self::asset_path( 'assets/photoswipe/photoswipe.css' );
		wp_register_style( SLUG . '-photoswipe', PLUGIN_URL . $ps_css, array(), self::version_for( $ps_css ) );

		if ( ! wp_script_is( SLUG, 'registered' ) ) {
			$js = self::asset_path( 'assets/js/frontend.js' );
			$ps_js = self::asset_path( 'assets/photoswipe/photoswipe.esm.js' );
			wp_register_script(
				SLUG,
				PLUGIN_URL . $js,
				array(),
				self::version_for( $js ),
				array(
					'in_footer' => true,
					'strategy'  => 'defer',
				)
			);
			wp_localize_script(
				SLUG,
				'shootcalTestimonialsFrontend',
				array(
					/* translators: %shown% is the visible review count; %total% is the total rendered count. */
					'shownSingular' => __( '%shown% of %total% testimonial shown', 'shootcal-testimonials' ),
					/* translators: %shown% is the visible review count; %total% is the total rendered count. */
					'shownPlural'   => __( '%shown% of %total% testimonials shown', 'shootcal-testimonials' ),
					'photoSwipeUrl' => PLUGIN_URL . $ps_js . '?ver=' . rawurlencode( self::version_for( $ps_js ) ),
					'moreReviews'   => __( 'More reviews are available', 'shootcal-testimonials' ),
					'continueReviews' => __( 'Continue to the next reviews', 'shootcal-testimonials' ),
					'loadingReviews' => __( 'Loading more reviews…', 'shootcal-testimonials' ),
					'loadFailed' => __( 'More reviews could not be loaded. Use Next reviews to continue.', 'shootcal-testimonials' ),
				)
			);
		}
	}

	/**
	 * Cache-busting version for one asset file.
	 *
	 * The host serves static files with a thirty day max-age and no revalidation, and
	 * the ?ver= query only changes when VERSION changes, so a fix shipped inside one
	 * release would stay invisible to returning visitors for a month. Appending the
	 * file's own modification time makes the query change exactly when the file does.
	 *
	 * @param string $relative Path below the plugin directory.
	 */
	public static function version_for( string $relative ): string {
		$file  = PLUGIN_DIR . $relative;
		$mtime = is_file( $file ) ? filemtime( $file ) : false;

		return VERSION . ( false === $mtime ? '' : '.' . $mtime );
	}

	/**
	 * Record that output happened.
	 *
	 * @param \WP_Post[] $posts    Rendered testimonials.
	 * @param bool       $has_more Whether View more is enabled.
	 */
	public function note_usage( array $posts, bool $has_more = false ): void {
		if ( array() !== $posts ) { $this->register_assets(); }
		if ( array() !== $posts ) {
			$this->used = true;
		}

		if ( array() !== $posts ) {
			$this->needs_script = true;
		}
	}

	/**
	 * Enqueue only what this request needs.
	 */
	public function enqueue(): void {
		if ( ! $this->used ) {
			return;
		}

		wp_enqueue_style( SLUG );
		wp_enqueue_style( SLUG . '-photoswipe' );

		if ( $this->needs_script ) {
			wp_enqueue_script( SLUG );
		}
	}
}
