// Share a game score: the phone's share sheet, else copy to the clipboard, else a prompt.
window.nxShare = function (text, messageEl) {
    if (navigator.share) {
        navigator.share({ text: text }).catch(function () {});
    } else if (navigator.clipboard) {
        navigator.clipboard.writeText(text).then(function () {
            if (messageEl) { messageEl.textContent = "Copied! Paste it anywhere."; }
        });
    } else {
        window.prompt("Copy your score:", text);
    }
};
