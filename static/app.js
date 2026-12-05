// Shared by every page: a loading bar that appears the moment a link is tapped
// or a search is sent, so it's clear the next page is on its way.
(function () {
    var bar = document.createElement("div");
    bar.id = "nav-progress";

    function start() {
        if (!bar.parentNode) {
            document.body.appendChild(bar);
        }
        bar.classList.remove("active");
        void bar.offsetWidth; // restart the animation
        bar.classList.add("active");
    }

    function stop() {
        bar.classList.remove("active");
    }

    document.addEventListener("click", function (event) {
        if (event.defaultPrevented || event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) {
            return;
        }
        var link = event.target.closest && event.target.closest("a[href]");
        if (!link || link.target === "_blank" || link.hasAttribute("download")) {
            return;
        }
        var url = new URL(link.href, location.href);
        if (url.origin !== location.origin) {
            return;
        }
        if (url.pathname === location.pathname && url.search === location.search && url.hash) {
            return; // jump within the page
        }
        start();
    });

    document.addEventListener("submit", function (event) {
        if (!event.defaultPrevented) {
            start();
        }
    });

    // Coming back with the Back button shows the old page from memory: hide the bar.
    window.addEventListener("pageshow", stop);
})();
