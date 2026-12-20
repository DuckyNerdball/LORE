// Top-bar redesign mocks: rewrites the real app's header in place (real CSS, real body), per option A | B | C.
// Used by the design-review screenshot script only; nothing here is imported by the app.
const I = {
  explore: '<path d="M12 3v4M12 17v4M3 12h4M17 12h4M6 6l2.5 2.5M15.5 15.5 18 18M18 6l-2.5 2.5M8.5 15.5 6 18"/>',
  read: '<path d="M4 5c3-1 6-1 8 1 2-2 5-2 8-1v13c-3-1-6-1-8 1-2-2-5-2-8-1z"/><path d="M12 6v13"/>',
  library: '<path d="M5 4h3v16H5zM10 4h3v16h-3zM15.5 5l3-.8 3.5 15-3 .8z"/>',
  add: '<path d="M12 5v14M5 12h14"/>',
  gear: '<circle cx="12" cy="12" r="3"/><path d="M12 3v3M12 18v3M3 12h3M18 12h3M5.6 5.6l2.1 2.1M16.3 16.3l2.1 2.1M18.4 5.6l-2.1 2.1M7.7 16.3l-2.1 2.1"/>',
  chat: '<path d="M4 5h16v11H9l-5 4z"/>',
  more: '<circle cx="5" cy="12" r="1.2"/><circle cx="12" cy="12" r="1.2"/><circle cx="19" cy="12" r="1.2"/>',
  scope: '<circle cx="12" cy="12" r="8"/><circle cx="12" cy="12" r="3"/>',
};
const svg = (n) => `<svg class="i" viewBox="0 0 24 24" aria-hidden="true">${I[n]}</svg>`;
const chip = (cls = "") => `<button class="tbtn scope ${cls}" type="button">${svg("scope")}<span class="t"><span class="s-full">Monte Cristo world · 1 of 4 books · read to ch. 116</span><span class="s-mid">1 of 4 books · ch. 116</span><span class="s-short">ch. 116</span></span><span class="caret">\u25be</span></button>`;
const chatBtn = (label = true) => `<button class="tbtn" type="button" aria-pressed="true">${svg("chat")}<span class="lbl">${label ? "Chat" : ""}</span></button>`;
const scopePop = `<div class="pop" style="top:56px;right:10px"><h4>World</h4><div class="row"><span>Monte Cristo world</span><span class="caret">\u25be</span></div><hr><h4>Books shown</h4>
<label><input type="checkbox" checked> The Count of Monte Cristo</label><label><input type="checkbox"> A Study in Scarlet</label><label><input type="checkbox"> The Sign of the Four</label><label><input type="checkbox"> The Wheel of Time</label><hr>
<h4>Spoiler limit</h4><div class="row"><span>Read to chapter 116 of 117</span></div><input type="range" min="0" max="117" value="116"><div class="row"><button class="tbtn" type="button">Reset</button><button class="tbtn primary" type="button">Done</button></div></div>`;
const menuPop = `<div class="pop" style="top:56px;right:10px;width:220px;gap:2px"><div class="item">${svg("library")}Library</div><div class="item">${svg("add")}Add book</div><hr><div class="item">${svg("gear")}Settings</div></div>`;
const sheetPop = `<div class="pop" style="top:84px;right:10px"><div class="row"><b>Library</b><button class="tbtn primary" type="button">${svg("add")} Add book</button></div><div class="row"><span>Books</span><span>Progress</span><span>Worlds</span></div><hr>
<div class="row"><span>The Count of Monte Cristo</span><span>ch. 116/117</span></div><div class="row"><span>A Study in Scarlet</span><span>done</span></div><div class="row"><span>The Sign of the Four</span><span>ch. 3/12</span></div><div class="row"><span>The Wheel of Time</span><span>not started</span></div></div>`;

export function applyTopbar(opt, open = false) {
  const header = document.querySelector("header");
  const mark = header.querySelector(".mark"), modes = header.querySelector(".mode-switch");
  const app = document.querySelector(".app");
  header.className = "mock"; header.replaceChildren();
  mark.innerHTML = `${mark.querySelector("svg").outerHTML}<span class="word">LORE</span>`;
  const rail = (on) => `<nav class="rail"><a class="${on === "explore" ? "on" : ""}">${svg("explore")}Explore</a><a class="${on === "read" ? "on" : ""}">${svg("read")}Read</a><a>${svg("library")}Library</a><a>${svg("add")}Add</a><span class="grow"></span><a>${svg("gear")}Settings</a></nav>`;
  const reading = app.classList.contains("reading");
  let pop = "";
  if (opt === "A") {
    header.append(mark, modes);
    header.insertAdjacentHTML("beforeend", `<span class="spacer"></span>${chip()}${chatBtn()}<button class="tbtn icon" type="button" aria-label="More">${svg("more")}</button>`);
    pop = open === "menu" ? menuPop : open ? scopePop : "";
  } else if (opt === "B") {
    app.classList.add("railed");
    header.append(mark);
    header.insertAdjacentHTML("beforeend", `<span class="spacer"></span>${chip()}${chatBtn()}`);
    document.body.insertAdjacentHTML("beforeend", rail(reading ? "read" : "explore"));
    modes.remove();
    pop = open ? scopePop.replace("right:10px", "right:10px") : "";
  } else {
    header.classList.add("rows");
    header.append(mark, modes);
    header.insertAdjacentHTML("beforeend", `<span class="spacer"></span><button class="tbtn" type="button">${svg("library")}<span class="lbl">Library</span></button>${chatBtn()}<button class="tbtn icon" type="button" aria-label="Settings">${svg("gear")}</button>
      <div class="strip"><span class="t"><b>Monte Cristo world</b> · 1 of 4 books · reading up to <b>ch. 116</b> of 117</span><span class="caret">\u25be</span></div>`);
    const padRead = document.querySelector(".pane.reader");
    if (reading && padRead) padRead.style.paddingTop = "84px";
    pop = open ? sheetPop : "";
  }
  if (pop) document.body.insertAdjacentHTML("beforeend", pop);
}

// Does the primary row stay on one line? (True when every direct child of the header sits on the first row.)
export function rowWraps() {
  const h = document.querySelector("header"); const kids = [...h.children].filter((c) => !c.classList.contains("strip") && c.offsetParent !== null);
  const tops = new Set(kids.map((c) => { const r = c.getBoundingClientRect(); return Math.round((r.top + r.bottom) / 2 / 6); }));
  return tops.size > 1 || h.scrollWidth > h.clientWidth + 1;
}
