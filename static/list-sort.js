// Tap a column header to sort a list by it; tap again to flip the order.
// Headers: <th><button data-sort="key" data-first="1|-1">; rows: [data-sort-item] with data-key values.
// The header the list starts sorted by has class "active" and data-way.
(function () {
    Array.prototype.forEach.call(document.querySelectorAll("[data-sortable]"), function (table) {
        var buttons = table.querySelectorAll("th button[data-sort]");
        Array.prototype.forEach.call(buttons, function (button) {
            button.addEventListener("click", function () {
                var key = button.dataset.sort, first = button.dataset.first * 1 || 1;
                var way = button.classList.contains("active") ? -(button.dataset.way * 1 || first) : first;
                var items = Array.prototype.slice.call(table.querySelectorAll("[data-sort-item]"));
                items.sort(function (a, b) {
                    var x = a.dataset[key], y = b.dataset[key];
                    return (isNaN(x) || isNaN(y) ? String(x).localeCompare(y) : x - y) * way;
                });
                items.forEach(function (item) {
                    item.parentNode.appendChild(item);
                    // Rows nested inside an item (industries in a sector) sort the same way.
                    var kids = Array.prototype.slice.call(item.querySelectorAll("[data-sort-child]"));
                    kids.sort(function (a, b) {
                        var x = a.dataset[key], y = b.dataset[key];
                        return (isNaN(x) || isNaN(y) ? String(x).localeCompare(y) : x - y) * way;
                    });
                    kids.forEach(function (kid) { item.appendChild(kid); });
                });
                Array.prototype.forEach.call(buttons, function (other) {
                    var on = other.dataset.sort === key;
                    other.classList.toggle("active", on);
                    other.dataset.way = on ? way : "";
                    var mark = other.querySelector(".sort-mark");
                    if (mark) { mark.remove(); }
                    if (on) { other.insertAdjacentHTML("beforeend", '<span class="sort-mark">' + (way > 0 ? "&#9650;" : "&#9660;") + "</span>"); }
                });
            });
        });
    });
})();
