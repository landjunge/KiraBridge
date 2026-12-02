"use strict";

const element = document.getElementById("terminal");
const terminal = new Terminal({
    screenReaderMode: true,
    scrollback: 1000,
    theme: { background: "#17191c", foreground: "#e7ecee", cursor: "#4fe08e" }
});
const host = window.webkit.messageHandlers.familyTerminal;
terminal.open(element);
terminal.onData((data) => host.postMessage({input: data}));
terminal.onResize(({cols, rows}) => host.postMessage({cols, rows}));
window.writeTerminal = (base64) => new Promise((resolve) => {
    const bytes = Uint8Array.from(atob(base64), (byte) => byte.charCodeAt(0));
    terminal.write(bytes, resolve);
});

window.finishTerminal = (message) => {
    terminal.options.disableStdin = true;
    terminal.writeln("\r\n" + message);
};

const screen = element.querySelector(".xterm-screen");
new ResizeObserver(() => {
    if (!screen.clientWidth || !screen.clientHeight || !element.clientWidth || !element.clientHeight) {
        return;
    }
    const cols = Math.min(1000, Math.floor((element.clientWidth - 32) / (screen.clientWidth / terminal.cols)));
    const rows = Math.min(1000, Math.floor((element.clientHeight - 16) / (screen.clientHeight / terminal.rows)));
    if (cols < 2 || rows < 2) {
        return;
    }
    if (cols !== terminal.cols || rows !== terminal.rows) {
        terminal.resize(cols, rows);
    }
}).observe(element);

host.postMessage({ready: true});
