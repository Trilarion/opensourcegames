/*
 * A tiny bit of JavaScript to improve the OSGL site.
 */

document.addEventListener('DOMContentLoaded', () => {

  // Get all "navbar-burger" elements
  const $navbarBurgers = Array.prototype.slice.call(document.querySelectorAll('.navbar-burger'), 0);

  // Check if there are any navbar burgers
  if ($navbarBurgers.length > 0) {

    // Add a click event on each of them
    $navbarBurgers.forEach( el => {
      el.addEventListener('click', () => {

        // Get the target from the "data-target" attribute
        const target = el.dataset.target;
        const $target = document.getElementById(target);

        // Toggle the "is-active" class on both the "navbar-burger" and the "navbar-menu"
        el.classList.toggle('is-active');
        $target.classList.toggle('is-active');

      });
    });
  }

  // in the mobile menu (below the navbar breakpoint of Bulma) the drop-down menus (Filter) are collapsed and opened by
  // tapping on them (see osgl.min.css), on desktop they open on hover
  const touchMenu = window.matchMedia('(max-width: 1023px)');
  document.querySelectorAll('.navbar-item.has-dropdown > .navbar-link').forEach(link => {
    link.setAttribute('aria-expanded', 'false');
    link.addEventListener('click', event => {
      if (!touchMenu.matches) {
        return;
      }
      event.preventDefault();
      const expanded = link.parentElement.classList.toggle('is-active');
      link.setAttribute('aria-expanded', expanded ? 'true' : 'false');
    });
  });

  // the back to top button (mobile only, see osgl.min.css) is shown after scrolling down more than one screen
  const backToTop = document.querySelector('.back-to-top');
  if (backToTop) {
    const update = () => backToTop.classList.toggle('is-visible', window.scrollY > window.innerHeight);
    window.addEventListener('scroll', update, {passive: true});
    update();
  }

});