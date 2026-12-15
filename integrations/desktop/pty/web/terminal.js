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

window.pasteTerminal = (text) => {
    const draft = text.replace(/\r\n?/g, "\n");
    if (!draft || /[\x00-\x08\x0b-\x1f\x7f]/.test(draft)) return;
    if (draft.includes("\n") && !terminal.modes.bracketedPasteMode) return;
    terminal.paste(draft);
};

window.finishTerminal = (message) => {
    terminal.options.disableStdin = true;
    terminal.writeln("\r\n" + message);
};

window.workerScreen = () => {
    const buffer = terminal.buffer.active;
    const rows = [];
    for (let row = Math.max(buffer.baseY, buffer.baseY + terminal.rows - 80);
         row < buffer.baseY + terminal.rows; row++) {
        rows.push(buffer.getLine(row)?.translateToString(true) ?? "");
    }
    return {
        text: rows.join("\n").slice(-24000),
        bracketedPaste: terminal.modes.bracketedPasteMode,
        applicationCursorKeys: terminal.modes.applicationCursorKeysMode,
    };
};

window.showWorkerInbox = (session, messages, title, confirmed, pending) => {
    const inbox = document.getElementById("worker-inbox");
    const opened = new Set([...inbox.querySelectorAll("details[open]")].map((row) => row.id));
    const previous = new Set([...inbox.querySelectorAll("details")].map((row) => row.id));
    const heading = document.createElement("strong");
    heading.textContent = title + " · " + session;
    const rows = [...messages].reverse().map((message, index) => {
        const row = document.createElement("details");
        row.id = message.id;
        row.open = opened.has(row.id) || (index === 0 && !previous.has(row.id));
        const summary = document.createElement("summary");
        summary.textContent = message.sender + " · " + (message.acknowledged ? confirmed : pending);
        const body = document.createElement("p");
        body.textContent = message.body;
        row.append(summary, body);
        return row;
    });
    inbox.replaceChildren(heading, ...rows);
    inbox.hidden = rows.length === 0;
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
