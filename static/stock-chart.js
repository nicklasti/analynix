// The price chart on a stock's page (TradingView Lightweight Charts, ~160 KB,
// served from this site). Drag a finger or the mouse across it to read the price
// on any day; the buttons underneath pick the time range.
(function () {
    var RANGES = [
        ["1M", "past month"],
        ["3M", "past 3 months"],
        ["6M", "past 6 months"],
        ["YTD", "this year"],
        ["1Y", "past year"],
        ["5Y", "past 5 years"],
        ["MAX", "all time"],
    ];
    var STORAGE_KEY = "chartRange";
    var UP = "#5cb85c";
    var DOWN = "#d9534f";

    function rangeStart(range, last) {
        var year = Number(last.slice(0, 4));
        var month = Number(last.slice(5, 7)) - 1;
        var day = Number(last.slice(8, 10));
        var start;
        switch (range) {
            case "1M": start = new Date(Date.UTC(year, month - 1, day)); break;
            case "3M": start = new Date(Date.UTC(year, month - 3, day)); break;
            case "6M": start = new Date(Date.UTC(year, month - 6, day)); break;
            case "YTD": return year + "-01-01";
            case "1Y": start = new Date(Date.UTC(year - 1, month, day)); break;
            case "5Y": start = new Date(Date.UTC(year - 5, month, day)); break;
            default: return "";
        }
        return start.toISOString().slice(0, 10);
    }

    function money(value) {
        return "$" + value.toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
    }

    function niceDate(iso) {
        var parts = iso.split("-");
        return new Date(Date.UTC(+parts[0], +parts[1] - 1, +parts[2])).toLocaleDateString("en-US", {
            month: "short", day: "numeric", year: "numeric", timeZone: "UTC",
        });
    }

    function todayInNewYork() {
        var now = new Date();
        var weekday = new Intl.DateTimeFormat("en-US", { timeZone: "America/New_York", weekday: "short" }).format(now);
        var date = new Intl.DateTimeFormat("en-CA", { timeZone: "America/New_York" }).format(now);
        return { date: date, weekend: weekday === "Sat" || weekday === "Sun" };
    }

    function init() {
        var box = document.getElementById("price-chart");
        var dataElement = document.getElementById("chart-data");
        var LC = window.LightweightCharts;
        if (!box || !dataElement || !LC) {
            return;
        }
        var points = JSON.parse(dataElement.textContent).map(function (p) {
            return { time: p[0], value: p[1] };
        });
        if (!points.length) {
            return;
        }
        var valueLabel = document.getElementById("chart-value");
        var changeLabel = document.getElementById("chart-change");
        var buttonsBox = document.getElementById("chart-ranges");

        var chart = LC.createChart(box, {
            autoSize: true,
            layout: {
                background: { type: "solid", color: "transparent" },
                textColor: "#b3c5d2",
                fontFamily: "verdana, sans-serif",
                fontSize: 11,
            },
            grid: { vertLines: { visible: false }, horzLines: { color: "rgba(124, 156, 236, 0.08)" } },
            rightPriceScale: { borderVisible: false, scaleMargins: { top: 0.12, bottom: 0.04 } },
            leftPriceScale: { visible: false },
            timeScale: { borderVisible: false, fixLeftEdge: true, fixRightEdge: true },
            crosshair: {
                mode: LC.CrosshairMode.Magnet,
                vertLine: { color: "#7c9cec", width: 1, style: LC.LineStyle.Dashed, labelVisible: false },
                horzLine: { visible: false, labelVisible: false },
            },
            localization: { priceFormatter: function (v) { return "$" + v.toFixed(2); } },
            // The page scrolls normally; touching the chart moves the crosshair instead
            // of panning or zooming it.
            handleScroll: false,
            handleScale: false,
        });
        var series = chart.addAreaSeries({
            lineWidth: 2,
            priceLineVisible: false,
            lastValueVisible: false,
            crosshairMarkerRadius: 5,
        });

        var range = "1Y";
        try {
            range = localStorage.getItem(STORAGE_KEY) || range;
        } catch (error) {}
        var shown = [];

        function describe(point) {
            var first = shown[0].value;
            var change = point.value - first;
            var pct = first ? (change / first) * 100 : 0;
            var sign = change >= 0 ? "+" : "−";
            valueLabel.textContent = money(point.value);
            var label = RANGES.filter(function (r) { return r[0] === range; })[0][1];
            var amount = sign + money(Math.abs(change)) + " (" + sign + Math.abs(pct).toFixed(2) + "%)";
            // The latest price shows the change over the whole range; any other day shows
            // its date and the change from the start of the range up to that day.
            changeLabel.textContent = point === shown[shown.length - 1] ? amount + " " + label : niceDate(point.time) + " · " + amount;
            changeLabel.style.color = change >= 0 ? UP : DOWN;
        }

        function draw() {
            var start = rangeStart(range, points[points.length - 1].time);
            shown = points.filter(function (p) { return p.time >= start; });
            if (shown.length < 2) {
                shown = points.slice(-2);
            }
            var up = shown[shown.length - 1].value >= shown[0].value;
            var color = up ? UP : DOWN;
            series.applyOptions({
                lineColor: color,
                topColor: up ? "rgba(92, 184, 92, 0.35)" : "rgba(217, 83, 79, 0.35)",
                bottomColor: "rgba(31, 45, 53, 0)",
                crosshairMarkerBackgroundColor: color,
            });
            series.setData(shown);
            chart.timeScale().fitContent();
            describe(shown[shown.length - 1]);
            Array.prototype.forEach.call(buttonsBox.children, function (button) {
                button.classList.toggle("active", button.dataset.range === range);
                button.setAttribute("aria-pressed", button.dataset.range === range ? "true" : "false");
            });
        }

        RANGES.forEach(function (r) {
            var button = document.createElement("button");
            button.type = "button";
            button.textContent = r[0];
            button.dataset.range = r[0];
            button.addEventListener("click", function () {
                range = r[0];
                try {
                    localStorage.setItem(STORAGE_KEY, range);
                } catch (error) {}
                draw();
            });
            buttonsBox.appendChild(button);
        });

        chart.subscribeCrosshairMove(function (param) {
            var data = param && param.time ? param.seriesData.get(series) : null;
            if (!data) {
                describe(shown[shown.length - 1]);
                return;
            }
            var point = shown.filter(function (p) { return p.time === data.time; })[0] || data;
            describe(point);
        });

        // Phones: touch and drag sideways to read any day right away (the chart library
        // only does this after a long press). Swiping up or down still scrolls the page.
        function touchAt(event) {
            var touch = event.touches[0];
            if (!touch) {
                return;
            }
            var x = touch.clientX - box.getBoundingClientRect().left;
            var index = Math.round(chart.timeScale().coordinateToLogical(x));
            if (!isFinite(index)) {
                return;
            }
            var point = shown[Math.max(0, Math.min(shown.length - 1, index))];
            chart.setCrosshairPosition(point.value, point.time, series);
            describe(point);
        }
        function touchEnd() {
            chart.clearCrosshairPosition();
            describe(shown[shown.length - 1]);
        }
        box.addEventListener("touchstart", touchAt, { passive: true });
        box.addEventListener("touchmove", touchAt, { passive: true });
        box.addEventListener("touchend", touchEnd);
        box.addEventListener("touchcancel", touchEnd);

        // The live price (see the script at the bottom of the page) moves today's point.
        document.addEventListener("livequote", function (event) {
            var price = event.detail && event.detail.price;
            var today = todayInNewYork();
            if (typeof price !== "number" || today.weekend) {
                return;
            }
            var last = points[points.length - 1];
            if (today.date > last.time) {
                points.push({ time: today.date, value: price });
            } else if (today.date === last.time) {
                last.value = price;
            } else {
                return;
            }
            draw();
        });

        draw();
    }

    if (document.readyState === "loading") {
        document.addEventListener("DOMContentLoaded", init);
    } else {
        init();
    }
})();
