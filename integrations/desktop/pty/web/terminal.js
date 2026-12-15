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

function openCodeModelHighlight(rows, buffer, firstRow) {
    let title = rows.length - 1;
    let heading;
    while (title >= 0 && !(heading = /^( +)Select model {2,}esc *$/.exec(rows[title]))) title--;
    if (!heading) return null;
    const modalLeft = Math.max(0, heading[1].length - 2);
    const modalRight = heading[0].trimEnd().length;
    const modalTexts = rows.map(row => row.slice(modalLeft, modalRight));
    const provider = rows.findIndex((row, i) => i > title &&
        (row.trim() === "Popular providers" || modalTexts[i].trim() === "Popular providers"));
    if (provider < 0) return null;
    const modelRows = rows.slice(title + 1, provider)
        .map((text, index) => ({text, index: title + 1 + index}))
        .filter(({index}) => modalTexts[index].trim());
    if (modelRows.length < 4 || modalTexts[modelRows[0].index].trim() !== "Search") return null;
    const labels = new Map();
    const freeRow = /^( *(?:● )?)([A-Za-z0-9][A-Za-z0-9. -]{1,93}?) {2,}Free *$/;
    for (const {text, index} of modelRows.slice(1)) {
        const full = freeRow.exec(text);
        const match = full || freeRow.exec(modalTexts[index]);
        if (!match || labels.has(match[2])) return null;
        const row = firstRow + index;
        const labelStart = (full ? 0 : modalLeft) + match[1].length;
        const line = buffer.getLine(row);
        const first = line?.getCell(labelStart);
        const last = line?.getCell(labelStart + match[2].length - 1);
        if (!first || !last || first.getBgColorMode() !== last.getBgColorMode()
            || first.getBgColor() !== last.getBgColor() || first.isInverse() !== last.isInverse()) return null;
        labels.set(match[2], [first.getBgColorMode(), first.getBgColor(), first.isInverse()].join("/"));
    }
    const styles = new Map();
    for (const [label, style] of labels) {
        if (!styles.has(style)) styles.set(style, []);
        styles.get(style).push(label);
    }
    if (styles.size !== 2) return null;
    const candidates = [...styles.values()].filter(group => group.length === 1);
    return candidates.length === 1 ? candidates[0][0] : null;
}

window.workerScreen = () => {
    const buffer = terminal.buffer.active;
    const rows = [];
    const first = Math.max(buffer.baseY, buffer.baseY + terminal.rows - 80);
    for (let row = first; row < buffer.baseY + terminal.rows; row++) {
        rows.push(buffer.getLine(row)?.translateToString(true) ?? "");
    }
    return {
        text: rows.join("\n").slice(-24000),
        bracketedPaste: terminal.modes.bracketedPasteMode,
        applicationCursorKeys: terminal.modes.applicationCursorKeysMode,
        openCodeModelHighlight: openCodeModelHighlight(rows, buffer, first),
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
