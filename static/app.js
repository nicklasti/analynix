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

// Ad slots stay folded away (see app.css) until AdSense marks the ad as filled, so
// visitors never see an empty box while an ad loads or when there's none to show.
(function () {
    function check(ins) {
        var slot = ins.closest(".ad-slot");
        if (slot) {
            slot.classList.toggle("ad-filled", ins.getAttribute("data-ad-status") === "filled");
        }
    }

    function watch() {
        var ads = document.querySelectorAll(".ad-slot ins.adsbygoogle");
        if (!ads.length || !window.MutationObserver) {
            return;
        }
        var observer = new MutationObserver(function (changes) {
            changes.forEach(function (change) { check(change.target); });
        });
        Array.prototype.forEach.call(ads, function (ins) {
            check(ins);
            observer.observe(ins, { attributes: true, attributeFilter: ["data-ad-status"] });
        });
    }

    if (document.readyState === "loading") {
        document.addEventListener("DOMContentLoaded", watch);
    } else {
        watch();
    }
})();

// List filters (Top/Low Rated, short squeeze): changing a filter reloads the list.
// Empty choices are left out of the address so it stays short and shareable.
(function () {
    document.addEventListener("change", function (event) {
        var form = event.target.form;
        if (!form || !form.hasAttribute("data-auto-submit")) {
            return;
        }
        Array.prototype.forEach.call(form.elements, function (field) {
            if (field.name && !field.value) {
                field.disabled = true;
            }
        });
        form.submit();
    });
    // Back to a filtered list from the browser's memory: re-enable the fields.
    window.addEventListener("pageshow", function () {
        Array.prototype.forEach.call(document.querySelectorAll("form[data-auto-submit] [disabled]"), function (field) {
            field.disabled = false;
        });
    });
})();

// "Show more" under the Performance and Valuation tables on a stock's page.
(function () {
    document.addEventListener("click", function (event) {
        var button = event.target.closest && event.target.closest(".more-toggle");
        if (!button) {
            return;
        }
        var rows = document.getElementById(button.getAttribute("aria-controls"));
        if (!rows) {
            return;
        }
        var open = button.getAttribute("aria-expanded") !== "true";
        rows.hidden = !open;
        button.setAttribute("aria-expanded", open ? "true" : "false");
        button.querySelector(".more-label").textContent = open ? "Show less" : "Show more";
    });
})();

// Search boxes: suggestions appear while typing (ticker or company name), tap one to open it.
(function () {
    function attach(input) {
        var form = input.form;
        var box = document.createElement("ul");
        box.className = "search-suggest";
        box.hidden = true;
        form.classList.add("has-suggest");
        form.appendChild(box);
        var timer, active = -1, items = [], last = "";

        function go(ticker) {
            location.href = form.getAttribute("action") + "?text=" + encodeURIComponent(ticker);
        }
        function hide() {
            box.hidden = true;
            active = -1;
        }
        function highlight(index) {
            active = index;
            Array.prototype.forEach.call(box.children, function (li, i) {
                li.classList.toggle("active", i === index);
            });
        }
        function show(results) {
            items = results;
            box.innerHTML = "";
            results.forEach(function (row, i) {
                var li = document.createElement("li");
                var t = document.createElement("span");
                t.className = "search-suggest-ticker";
                t.textContent = row.ticker;
                var c = document.createElement("span");
                c.className = "search-suggest-name";
                c.textContent = row.company;
                li.appendChild(t);
                li.appendChild(c);
                li.addEventListener("mousedown", function (event) {
                    event.preventDefault(); // keep focus so the tap isn't lost
                    go(row.ticker);
                });
                box.appendChild(li);
            });
            box.hidden = !results.length;
            active = -1;
        }
        input.addEventListener("input", function () {
            clearTimeout(timer);
            var text = input.value.trim();
            if (!text) {
                hide();
                return;
            }
            timer = setTimeout(function () {
                last = text;
                fetch("/api/search?q=" + encodeURIComponent(text))
                    .then(function (r) { return r.json(); })
                    .then(function (data) {
                        if (last === text && input.value.trim() === text) {
                            show(data.results || []);
                        }
                    })
                    .catch(function () {});
            }, 150);
        });
        input.addEventListener("keydown", function (event) {
            if (box.hidden) {
                return;
            }
            if (event.key === "ArrowDown") {
                event.preventDefault();
                highlight(Math.min(active + 1, items.length - 1));
            } else if (event.key === "ArrowUp") {
                event.preventDefault();
                highlight(Math.max(active - 1, 0));
            } else if (event.key === "Enter" && active >= 0) {
                event.preventDefault();
                go(items[active].ticker);
            } else if (event.key === "Escape") {
                hide();
            }
        });
        input.addEventListener("blur", function () { setTimeout(hide, 150); });
    }

    function init() {
        Array.prototype.forEach.call(document.querySelectorAll('form[action="overview"] input[name="text"]'), attach);
    }
    if (document.readyState === "loading") {
        document.addEventListener("DOMContentLoaded", init);
    } else {
        init();
    }
})();
