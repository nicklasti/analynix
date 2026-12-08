// The price chart on a stock's page (TradingView Lightweight Charts, ~160 KB,
// served from this site). Drag a finger or the mouse across it to read the price
// on any day; the buttons underneath pick the time range, and the ones below them
// add the 50- and 200-day moving averages and the RSI (worked out here in the
// browser from the prices already on the page, so they cost nothing to serve).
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
    var STUDIES_KEY = "chartStudies";
    var STUDIES = [
        { id: "sma50", label: "SMA 50", color: "#f0ad4e", help: "Average price over the last 50 trading days" },
        { id: "sma200", label: "SMA 200", color: "#b98cf5", help: "Average price over the last 200 trading days" },
        { id: "rsi", label: "RSI", color: "#7c9cec", help: "Momentum from 0 to 100: above 70 is often overbought, below 30 oversold" },
    ];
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

    // Simple moving average of the closing prices: {time, value} from the day there
    // are enough prices before it.
    function movingAverage(points, days) {
        var out = [];
        var sum = 0;
        for (var i = 0; i < points.length; i++) {
            sum += points[i].value;
            if (i >= days) {
                sum -= points[i - days].value;
            }
            if (i >= days - 1) {
                out.push({ time: points[i].time, value: sum / days });
            }
        }
        return out;
    }

    // Wilder's 14-day relative strength index.
    function relativeStrength(points, days) {
        var out = [];
        var gain = 0;
        var loss = 0;
        for (var i = 1; i < points.length; i++) {
            var change = points[i].value - points[i - 1].value;
            var up = Math.max(change, 0);
            var down = Math.max(-change, 0);
            if (i <= days) {
                gain += up / days;
                loss += down / days;
                if (i < days) {
                    continue;
                }
            } else {
                gain = (gain * (days - 1) + up) / days;
                loss = (loss * (days - 1) + down) / days;
            }
            out.push({ time: points[i].time, value: loss === 0 ? 100 : 100 - 100 / (1 + gain / loss) });
        }
        return out;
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
            rightPriceScale: { borderVisible: false, scaleMargins: { top: 0.12, bottom: 0.04 }, minimumWidth: 64 },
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

        // --- Indicators -------------------------------------------------------
        var studiesBox = document.getElementById("chart-studies");
        var rsiBox = document.getElementById("rsi-box");
        var rsiValue = document.getElementById("rsi-value");
        var active = {};
        try {
            (localStorage.getItem(STUDIES_KEY) || "").split(",").forEach(function (id) {
                if (id) {
                    active[id] = true;
                }
            });
        } catch (error) {}
        var lines = {};
        var full = {};
        var rsiChart = null;
        var rsiSeries = null;

        function studyData(id) {
            if (!full[id]) {
                full[id] = id === "rsi" ? relativeStrength(points, 14)
                    : movingAverage(points, id === "sma50" ? 50 : 200);
            }
            return full[id];
        }

        function makeRsiChart() {
            rsiChart = LC.createChart(document.getElementById("rsi-chart"), {
                autoSize: true,
                layout: {
                    background: { type: "solid", color: "transparent" },
                    textColor: "#b3c5d2",
                    fontFamily: "verdana, sans-serif",
                    fontSize: 10,
                    attributionLogo: false, // the price chart above already credits TradingView
                },
                grid: { vertLines: { visible: false }, horzLines: { visible: false } },
                rightPriceScale: { borderVisible: false, minimumWidth: 64, scaleMargins: { top: 0.08, bottom: 0.08 }, ticksVisible: false },
                timeScale: { visible: false, fixLeftEdge: true, fixRightEdge: true },
                crosshair: { vertLine: { visible: false }, horzLine: { visible: false } },
                handleScroll: false,
                handleScale: false,
            });
            rsiSeries = rsiChart.addLineSeries({
                color: "#7c9cec",
                lineWidth: 2,
                priceLineVisible: false,
                lastValueVisible: false,
                autoscaleInfoProvider: function () {
                    return { priceRange: { minValue: 0, maxValue: 100 } };
                },
            });
            [30, 70].forEach(function (level) {
                rsiSeries.createPriceLine({
                    price: level,
                    color: level === 70 ? "rgba(217, 83, 79, 0.6)" : "rgba(92, 184, 92, 0.6)",
                    lineWidth: 1,
                    lineStyle: LC.LineStyle.Dashed,
                    axisLabelVisible: false,
                    title: String(level),
                });
            });
        }

        function inRange(data, start) {
            return data.filter(function (p) { return p.time >= start; });
        }

        function drawStudies(start) {
            STUDIES.forEach(function (study) {
                if (study.id === "rsi") {
                    return;
                }
                if (active[study.id]) {
                    if (!lines[study.id]) {
                        lines[study.id] = chart.addLineSeries({
                            color: study.color,
                            lineWidth: 1.5,
                            priceLineVisible: false,
                            lastValueVisible: false,
                            crosshairMarkerVisible: false,
                        });
                    }
                    lines[study.id].setData(inRange(studyData(study.id), start));
                } else if (lines[study.id]) {
                    chart.removeSeries(lines[study.id]);
                    delete lines[study.id];
                }
            });
            rsiBox.hidden = !active.rsi;
            if (active.rsi) {
                if (!rsiChart) {
                    makeRsiChart();
                }
                var rsi = inRange(studyData("rsi"), start);
                rsiSeries.setData(rsi);
                rsiChart.timeScale().fitContent();
                showRsi(rsi.length ? rsi[rsi.length - 1].value : null);
            }
            Array.prototype.forEach.call(studiesBox.children, function (button) {
                var on = !!active[button.dataset.study];
                button.classList.toggle("active", on);
                button.setAttribute("aria-pressed", on ? "true" : "false");
            });
            studyValues(null);
        }

        function showRsi(value) {
            if (value === null || value === undefined) {
                rsiValue.textContent = "";
                return;
            }
            var note = value >= 70 ? " · overbought" : value <= 30 ? " · oversold" : "";
            rsiValue.textContent = value.toFixed(1) + note;
            rsiValue.style.color = value >= 70 ? DOWN : value <= 30 ? UP : "#fff";
        }

        // The averages' values on the chosen day (or the latest), next to their buttons.
        function studyValues(time) {
            Array.prototype.forEach.call(studiesBox.children, function (button) {
                var id = button.dataset.study;
                var label = button.querySelector(".study-value");
                if (!active[id] || id === "rsi") {
                    label.textContent = "";
                    return;
                }
                var data = studyData(id);
                var point = null;
                if (time) {
                    point = data.filter(function (p) { return p.time === time; })[0];
                } else {
                    point = data[data.length - 1];
                }
                label.textContent = point ? money(point.value) : "";
            });
            if (active.rsi) {
                var rsiData = studyData("rsi");
                var at = time ? rsiData.filter(function (p) { return p.time === time; })[0] : rsiData[rsiData.length - 1];
                showRsi(at ? at.value : null);
            }
        }

        STUDIES.forEach(function (study) {
            var button = document.createElement("button");
            button.type = "button";
            button.dataset.study = study.id;
            button.title = study.help;
            button.innerHTML = '<span class="study-swatch"></span><span></span><span class="study-value"></span>';
            button.querySelector(".study-swatch").style.background = study.color;
            button.children[1].textContent = study.label;
            button.addEventListener("click", function () {
                active[study.id] = !active[study.id];
                try {
                    localStorage.setItem(STUDIES_KEY, Object.keys(active).filter(function (k) { return active[k]; }).join(","));
                } catch (error) {}
                full = {};
                drawStudies(shown[0].time);
            });
            studiesBox.appendChild(button);
        });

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
            drawStudies(shown[0].time);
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
                studyValues(null);
                return;
            }
            var point = shown.filter(function (p) { return p.time === data.time; })[0] || data;
            describe(point);
            studyValues(point.time);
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
            studyValues(point.time);
        }
        function touchEnd() {
            chart.clearCrosshairPosition();
            describe(shown[shown.length - 1]);
            studyValues(null);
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
            full = {};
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
