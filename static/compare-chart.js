// The "Price change compared" chart on a stock's page: one line per company, each
// the % change since the start of the chosen range. Drag across it to read a day;
// tap a name in the legend to hide or show its line.
(function () {
    var RANGES = ["1M", "3M", "6M", "YTD", "1Y", "5Y"];
    var COLORS = ["#7c9cec", "#f0ad4e", "#5cb85c", "#e377c2", "#17becf", "#ef7a76"];
    var STORAGE_KEY = "compareRange";

    function rangeStart(range, last) {
        var year = Number(last.slice(0, 4));
        var month = Number(last.slice(5, 7)) - 1;
        var day = Number(last.slice(8, 10));
        var months = { "1M": 1, "3M": 3, "6M": 6, "1Y": 12, "5Y": 60 }[range];
        if (range === "YTD") {
            return year + "-01-01";
        }
        return new Date(Date.UTC(year, month - months, day)).toISOString().slice(0, 10);
    }

    function pct(value) {
        return (value >= 0 ? "+" : "−") + Math.abs(value).toFixed(1) + "%";
    }

    function niceDate(iso) {
        var parts = iso.split("-");
        return new Date(Date.UTC(+parts[0], +parts[1] - 1, +parts[2])).toLocaleDateString("en-US", {
            month: "short", day: "numeric", year: "numeric", timeZone: "UTC",
        });
    }

    function init() {
        var box = document.getElementById("compare-chart");
        var dataElement = document.getElementById("compare-data");
        var LC = window.LightweightCharts;
        if (!box || !dataElement || !LC) {
            return;
        }
        var stocks = JSON.parse(dataElement.textContent);
        if (stocks.length < 2) {
            return;
        }
        var legendBox = document.getElementById("compare-legend");
        var buttonsBox = document.getElementById("compare-ranges");
        var lastDay = stocks.map(function (s) { return s.points[s.points.length - 1][0]; }).sort().pop();

        var chart = LC.createChart(box, {
            autoSize: true,
            layout: {
                background: { type: "solid", color: "transparent" },
                textColor: "#b3c5d2",
                fontFamily: "verdana, sans-serif",
                fontSize: 11,
            },
            grid: { vertLines: { visible: false }, horzLines: { color: "rgba(124, 156, 236, 0.08)" } },
            rightPriceScale: { borderVisible: false, scaleMargins: { top: 0.08, bottom: 0.06 } },
            timeScale: { borderVisible: false, fixLeftEdge: true, fixRightEdge: true },
            crosshair: {
                mode: LC.CrosshairMode.Normal,
                vertLine: { color: "#7c9cec", width: 1, style: LC.LineStyle.Dashed, labelVisible: false },
                horzLine: { visible: false, labelVisible: false },
            },
            localization: { priceFormatter: function (v) { return v.toFixed(0) + "%"; } },
            handleScroll: false,
            handleScale: false,
        });

        var range = "1Y";
        try {
            range = localStorage.getItem(STORAGE_KEY) || range;
        } catch (error) {}
        if (RANGES.indexOf(range) < 0) {
            range = "1Y";
        }

        var lines = stocks.map(function (stock, index) {
            var color = COLORS[index % COLORS.length];
            var series = chart.addLineSeries({
                color: color,
                lineWidth: index === 0 ? 3 : 2,
                priceLineVisible: false,
                lastValueVisible: false,
                crosshairMarkerRadius: 4,
            });
            var item = document.createElement("button");
            item.type = "button";
            item.className = "compare-legend-item";
            item.setAttribute("aria-pressed", "true");
            item.innerHTML = '<span class="swatch"></span><span class="ticker"></span><span class="value"></span>';
            item.querySelector(".swatch").style.background = color;
            item.querySelector(".ticker").textContent = stock.ticker;
            item.title = stock.name;
            legendBox.appendChild(item);
            var line = { stock: stock, series: series, item: item, shown: [], visible: true };
            item.addEventListener("click", function () {
                line.visible = !line.visible;
                series.applyOptions({ visible: line.visible });
                item.setAttribute("aria-pressed", line.visible ? "true" : "false");
                item.classList.toggle("off", !line.visible);
            });
            return line;
        });

        var dateLabel = document.createElement("span");
        dateLabel.className = "compare-date";
        legendBox.appendChild(dateLabel);

        function showValues(time) {
            lines.forEach(function (line) {
                var points = line.shown;
                var value = null;
                if (points.length) {
                    if (!time) {
                        value = points[points.length - 1].value;
                    } else {
                        for (var i = points.length - 1; i >= 0; i--) {
                            if (points[i].time <= time) {
                                value = points[i].value;
                                break;
                            }
                        }
                    }
                }
                var label = line.item.querySelector(".value");
                label.textContent = value === null ? "–" : pct(value);
                label.style.color = value === null ? "" : value >= 0 ? "#5cb85c" : "#ef7a76";
            });
            dateLabel.textContent = time ? niceDate(time) : range === "YTD" ? "this year" : "past " + range.replace("M", " mo").replace("Y", " yr");
        }

        function draw() {
            var start = rangeStart(range, lastDay);
            lines.forEach(function (line) {
                var points = line.stock.points.filter(function (p) { return p[0] >= start; });
                var base = points.length ? points[0][1] : null;
                line.shown = base ? points.map(function (p) {
                    return { time: p[0], value: (100 * (p[1] - base)) / base };
                }) : [];
                line.series.setData(line.shown);
            });
            chart.timeScale().fitContent();
            showValues(null);
            Array.prototype.forEach.call(buttonsBox.children, function (button) {
                button.classList.toggle("active", button.dataset.range === range);
                button.setAttribute("aria-pressed", button.dataset.range === range ? "true" : "false");
            });
        }

        RANGES.forEach(function (r) {
            var button = document.createElement("button");
            button.type = "button";
            button.textContent = r;
            button.dataset.range = r;
            button.addEventListener("click", function () {
                range = r;
                try {
                    localStorage.setItem(STORAGE_KEY, range);
                } catch (error) {}
                draw();
            });
            buttonsBox.appendChild(button);
        });

        chart.subscribeCrosshairMove(function (param) {
            showValues(param && param.time ? param.time : null);
        });

        // Phones: drag sideways to read any day right away.
        function longest() {
            return lines.reduce(function (best, line) { return line.shown.length > best.shown.length ? line : best; }, lines[0]);
        }
        function touchAt(event) {
            var touch = event.touches[0];
            if (!touch) {
                return;
            }
            var x = touch.clientX - box.getBoundingClientRect().left;
            var index = Math.round(chart.timeScale().coordinateToLogical(x));
            var line = longest();
            if (!isFinite(index) || !line.shown.length) {
                return;
            }
            var point = line.shown[Math.max(0, Math.min(line.shown.length - 1, index))];
            chart.setCrosshairPosition(point.value, point.time, line.series);
            showValues(point.time);
        }
        function touchEnd() {
            chart.clearCrosshairPosition();
            showValues(null);
        }
        box.addEventListener("touchstart", touchAt, { passive: true });
        box.addEventListener("touchmove", touchAt, { passive: true });
        box.addEventListener("touchend", touchEnd);
        box.addEventListener("touchcancel", touchEnd);

        draw();
    }

    if (document.readyState === "loading") {
        document.addEventListener("DOMContentLoaded", init);
    } else {
        init();
    }
})();
