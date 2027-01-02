// The games are written in lowercase, but acronyms (CPI, IPO) and tickers (NVDA) stay in capitals.
(function () {
    // For puzzles written all in capitals, where a real acronym can't be told apart.
    var ACRONYMS = ("IPO ETF CPI PPI PCE GDP EPS ROE ROI ROA SEC FOMC FED NYSE NASDAQ S&P IRA APR APY CEO CFO COO CTO " +
        "AI EV REIT SPAC M&A LBO OTC FDIC FX VIX YTD ATH BTC ETH NFT ISM PMI EBIT EBITDA DCF NAV AUM ESG IRS USD EUR " +
        "JPY GBP CNY QE QT IMF ECB BOJ OPEC WTI DJIA HFT ATM 401K CD CDS MBS ABS CLO DRIP ETN ADR AMEX LIBOR SOFR TIPS").split(" ");
    var KNOWN = {};
    ACRONYMS.forEach(function (a) { KNOWN[a] = true; });

    function keepCaps(word, allCaps) {
        var core = word.replace(/^[^A-Za-z0-9&]+|[^A-Za-z0-9&]+$/g, "");
        if (/^[A-Z]o[A-Z]$/.test(core)) { return true; } // MoM, YoY, QoQ
        if (!/[A-Z]/.test(core) || core !== core.toUpperCase()) { return false; }
        if (allCaps) { return !!KNOWN[core]; }
        return core.replace(/[^A-Za-z]/g, "").length >= 2 || /[0-9&]/.test(core);
    }

    // allCaps: the text came in all capitals (older puzzles), so only known acronyms stay up.
    window.nxCase = function (text, allCaps) {
        return String(text || "").split(/(\s+)/).map(function (part) {
            return keepCaps(part, allCaps) ? part : part.toLowerCase();
        }).join("");
    };
})();
