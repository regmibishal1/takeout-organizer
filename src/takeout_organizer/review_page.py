"""The review page: one HTML document with its style and script inside, so
nothing is loaded from anywhere else. Every name and path from the library
is put on the page as text, never as markup.

Like the report it aims at WCAG 2.2 AA: landmarks and a skip link, real
buttons, a live status line, alt text on every picture, visible focus, text
for every state (never color alone), and the report's colors in light and
dark mode. Every action has a key.
"""

PAGE = r"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Takeout Organizer review</title>
<style>
:root {
  --surface: #FFFFFF; --surface-alt: #F5F6F8; --text: #1B1F24; --text-muted: #57606A;
  --primary: #0B5CAD; --on-primary: #FFFFFF; --success: #116329; --warning: #8A5300;
  --error: #B42318; --border-input: #6E7781; --focus: #0B5CAD; --track: #DDE1E6;
}
@media (prefers-color-scheme: dark) {
  :root {
    --surface: #17191C; --surface-alt: #202327; --text: #E6E8EB; --text-muted: #A9B1BA;
    --primary: #6CB0F5; --on-primary: #10243A; --success: #4AC26B; --warning: #E3A008;
    --error: #FF8A80; --border-input: #7D8590; --focus: #6CB0F5; --track: #30363D;
  }
}
* { box-sizing: border-box; }
body {
  margin: 0; background: var(--surface); color: var(--text);
  font: 16px/1.5 system-ui, -apple-system, "Segoe UI", Roboto, sans-serif;
}
.page { max-width: 1400px; margin: 0 auto; padding: 0 24px 48px; }
@media (max-width: 600px) { .page { padding: 0 12px 32px; } }
.skip { position: absolute; left: -9999px; }
.skip:focus { left: 16px; top: 16px; background: var(--surface); padding: 8px; z-index: 10; }
a { color: var(--primary); }
button, select, input {
  font: inherit; color: var(--text); background: var(--surface);
  border: 1px solid var(--border-input); border-radius: 6px; padding: 8px 14px;
  min-height: 40px;
}
button { cursor: pointer; }
button:hover:not(:disabled) { background: var(--surface-alt); }
button:disabled { opacity: 0.55; cursor: default; }
button.primary { background: var(--primary); color: var(--on-primary); border-color: var(--primary); }
button.primary:hover:not(:disabled) { filter: brightness(1.08); background: var(--primary); }
button[aria-current="page"] { border-bottom: 3px solid var(--primary); font-weight: 600; }
a:focus, button:focus, input:focus, select:focus, [tabindex]:focus {
  outline: 2px solid var(--focus); outline-offset: 2px;
}
h1 { font-size: 26px; line-height: 34px; font-weight: 600; margin: 24px 0 2px; }
h2 { font-size: 21px; margin: 28px 0 10px; }
h3 { font-size: 17px; margin: 20px 0 8px; }
.muted { color: var(--text-muted); font-size: 14px; overflow-wrap: anywhere; }
nav.views { display: flex; flex-wrap: wrap; gap: 8px; margin: 16px 0 8px; }
nav.views .spacer { flex: 1; }
main[tabindex]:focus { outline: none; }
#status { min-height: 24px; margin: 8px 0; }
#status.problem { color: var(--error); font-weight: 600; }
.tiles { display: grid; grid-template-columns: repeat(auto-fit, minmax(180px, 1fr)); gap: 14px; }
.tile { padding: 14px; border: 1px solid var(--border-input); border-radius: 8px; }
.tile .value { font-size: 26px; font-weight: 600; font-variant-numeric: tabular-nums; }
.tile .label { font-size: 14px; color: var(--text-muted); }
table { border-collapse: collapse; width: 100%; font-variant-numeric: tabular-nums; }
caption { text-align: left; font-weight: 600; padding: 8px 0; }
th, td { text-align: left; padding: 8px; border-bottom: 1px solid var(--track); }
td.num, th.num { text-align: right; }
.bar { display: flex; flex-wrap: wrap; gap: 8px; align-items: center; margin: 12px 0; }
.bar label { font-size: 14px; color: var(--text-muted); display: flex; gap: 6px; align-items: center; }
.pair { display: grid; grid-template-columns: 1fr 1fr; gap: 16px; }
@media (max-width: 800px) { .pair { grid-template-columns: 1fr; } }
.side { border: 1px solid var(--border-input); border-radius: 8px; padding: 12px; margin: 0; }
.side.kept { border-color: var(--success); border-width: 2px; }
.side.gone { border-color: var(--error); border-style: dashed; }
.side img, .side .noimg {
  width: 100%; height: min(56vh, 680px); object-fit: contain; background: var(--surface-alt);
  border-radius: 4px; display: block;
}
.noimg { display: flex; align-items: center; justify-content: center; color: var(--text-muted); }
dl.facts { display: grid; grid-template-columns: max-content 1fr; gap: 2px 14px; margin: 10px 0 0; font-size: 14px; }
dl.facts dt { color: var(--text-muted); }
dl.facts dd { margin: 0; overflow-wrap: anywhere; }
dd.differs { font-weight: 600; }
.badge { font-weight: 600; }
.badge.kept { color: var(--success); }
.badge.gone { color: var(--error); }
.badge.look { color: var(--warning); }
.grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(170px, 1fr)); gap: 12px; }
.cell {
  border: 1px solid var(--track); border-radius: 8px; padding: 6px; text-align: left;
  display: block; width: 100%; min-height: 0; background: var(--surface);
}
.cell img, .cell .noimg { width: 100%; height: 130px; object-fit: cover; border-radius: 4px; background: var(--surface-alt); display: block; }
.cell .name { font-size: 13px; overflow-wrap: anywhere; margin-top: 4px; display: block; }
.cell .sub { font-size: 12px; color: var(--text-muted); display: block; }
dialog { border: 1px solid var(--border-input); border-radius: 10px; padding: 16px; width: min(1100px, 96vw); background: var(--surface); color: var(--text); }
dialog::backdrop { background: rgba(0, 0, 0, 0.6); }
dialog img, dialog video { max-width: 100%; max-height: 66vh; display: block; margin: 0 auto; background: var(--surface-alt); }
kbd { border: 1px solid var(--border-input); border-radius: 4px; padding: 0 5px; font-size: 13px; }
ul.plain { padding-left: 20px; }
.row { display: flex; gap: 12px; align-items: center; border-bottom: 1px solid var(--track); padding: 10px 0; }
.row img, .row .noimg { width: 96px; height: 72px; object-fit: cover; border-radius: 4px; background: var(--surface-alt); flex: none; }
.row .grow { flex: 1; min-width: 0; overflow-wrap: anywhere; }
</style>
</head>
<body>
<a class="skip" href="#main">Skip to content</a>
<div class="page">
<header>
<h1>Takeout Organizer review</h1>
<p class="muted" id="where">Loading the library...</p>
<nav class="views" aria-label="Views">
<button type="button" data-view="overview">Overview</button>
<button type="button" data-view="pairs">Possible duplicates</button>
<button type="button" data-view="browse">All files</button>
<button type="button" data-view="aside">Set aside</button>
<span class="spacer"></span>
<button type="button" id="finish">Finish</button>
</nav>
</header>
<main id="main" tabindex="-1">
<div id="status" role="status" aria-live="polite"></div>
<section id="view-overview" aria-labelledby="h-overview"><h2 id="h-overview">Overview</h2><div id="overview"></div></section>
<section id="view-pairs" aria-labelledby="h-pairs" hidden><h2 id="h-pairs">Possible duplicates</h2><div id="pairs"></div></section>
<section id="view-browse" aria-labelledby="h-browse" hidden><h2 id="h-browse">All files</h2><div id="browse"></div></section>
<section id="view-aside" aria-labelledby="h-aside" hidden><h2 id="h-aside">Set aside</h2><div id="aside"></div></section>
</main>
</div>
<dialog id="detail" aria-labelledby="detail-title"></dialog>
<script>
"use strict";
var S = null;            // the library, from api/state
var view = "overview";
var pairAt = 0;          // index into S.pairs
var pairShow = "open";   // open, decided, all
var page = 0;
var PER_PAGE = 120;
var filters = { folder: "", kind: "", look: "", text: "" };
var infoCache = {};
var busy = false;
var stopped = false;

function el(tag, props) {
  var node = document.createElement(tag);
  var key;
  for (key in (props || {})) {
    if (key === "text") { node.textContent = props[key]; }
    else if (key === "cls") { node.className = props[key]; }
    else if (key === "on") { for (var ev in props.on) { node.addEventListener(ev, props.on[ev]); } }
    else if (props[key] !== null && props[key] !== undefined && props[key] !== false) {
      node.setAttribute(key, props[key] === true ? "" : props[key]);
    }
  }
  for (var i = 2; i < arguments.length; i++) {
    var child = arguments[i];
    if (child === null || child === undefined) { continue; }
    node.appendChild(typeof child === "string" ? document.createTextNode(child) : child);
  }
  return node;
}
function clear(node) { while (node.firstChild) { node.removeChild(node.firstChild); } return node; }
function byId(id) { return document.getElementById(id); }
function say(message, problem) {
  var status = byId("status");
  status.textContent = message || "";
  status.className = problem ? "problem" : "";
}
function count(number) { return Number(number).toLocaleString("en-US"); }
function sizeText(bytes) {
  if (bytes >= 1073741824) { return (bytes / 1073741824).toFixed(2) + " GB"; }
  if (bytes >= 1048576) { return (bytes / 1048576).toFixed(1) + " MB"; }
  return Math.max(1, Math.round(bytes / 1024)).toLocaleString("en-US") + " KB";
}
function nameOf(item) { return item.p.split("/").pop(); }
function folderOf(item) { var parts = item.p.split("/"); parts.pop(); return parts.join("/") || "(top folder)"; }
function dateText(item) { return item.d ? item.d.replace("T", " ") : "none"; }
var SOURCES = {
  "sidecar": "Google sidecar", "exif": "the file itself", "filename": "the file name",
  "upload": "upload date (a guess)", "file time": "file time (a guess)"
};
function sourceText(item) { return item.ds ? (SOURCES[item.ds] || item.ds) : "not recorded"; }
function needsLook(item) {
  if (item.st === "missing") { return "Not found in the library"; }
  if (item.n) { return "Copied without new metadata"; }
  if (item.ds === "upload" || item.ds === "file time") { return "Only a guessed date"; }
  return "";
}

function api(path, body) {
  var options = body === undefined ? {} : {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body)
  };
  return fetch(path, options).then(function (response) {
    return response.json().then(function (data) {
      if (!response.ok) { throw new Error(data.error || "The request failed."); }
      return data;
    });
  });
}

function picture(item, kind, alt) {
  if (item.k !== "photo" || item.st === "missing") {
    return el("div", { cls: "noimg", role: "img", "aria-label": alt },
              item.st === "missing" ? "Not found" : (item.k === "video" ? "Video" : "No preview"));
  }
  var image = el("img", { src: kind + "/" + item.i, alt: alt, loading: "lazy" });
  image.addEventListener("error", function () {
    var box = el("div", { cls: "noimg", role: "img", "aria-label": alt }, "No preview");
    if (image.parentNode) { image.parentNode.replaceChild(box, image); }
  });
  return image;
}

function fact(list, name, value, differs) {
  list.appendChild(el("dt", { text: name }));
  list.appendChild(el("dd", { text: value, cls: differs ? "differs" : null }));
}

function facts(item, other) {
  var list = el("dl", { cls: "facts" });
  fact(list, "Name", nameOf(item), other && nameOf(other) !== nameOf(item));
  fact(list, "Folder", folderOf(item), other && folderOf(other) !== folderOf(item));
  fact(list, "Size", sizeText(item.s), other && other.s !== item.s);
  var pixels = el("dd", { text: item.k === "photo" ? "..." : "not a photo" });
  list.appendChild(el("dt", { text: "Pixels" }));
  list.appendChild(pixels);
  if (item.k === "photo" && item.st !== "missing") {
    info(item.i).then(function (data) {
      pixels.textContent = data.width ? data.width + " by " + data.height : "not readable";
      if (other && infoCache[other.i] && infoCache[other.i].width &&
          (infoCache[other.i].width !== data.width || infoCache[other.i].height !== data.height)) {
        pixels.className = "differs";
      }
    });
  }
  fact(list, "Date", dateText(item), other && other.d !== item.d);
  fact(list, "Date from", sourceText(item), other && other.ds !== item.ds);
  fact(list, "In the export", item.o || "(top folder)", other && other.o !== item.o);
  if (item.c && item.c.length) { fact(list, "Identical copies not copied", item.c.join(", ")); }
  if (item.n) { fact(list, "No new metadata", item.n); }
  return list;
}

function info(id) {
  if (infoCache[id]) { return Promise.resolve(infoCache[id]); }
  return api("api/info/" + id).then(function (data) { infoCache[id] = data; return data; })
    .catch(function () { return { width: 0, height: 0 }; });
}

/* ---- overview ---- */
function renderOverview() {
  var box = clear(byId("overview"));
  var items = S.items, photos = 0, videos = 0, others = 0, aside = 0, look = 0, missing = 0;
  var folders = {};
  items.forEach(function (item) {
    if (item.st === "aside") { aside++; return; }
    if (item.k === "photo") { photos++; } else if (item.k === "video") { videos++; } else { others++; }
    if (item.st === "missing") { missing++; }
    if (needsLook(item)) { look++; }
    var folder = folderOf(item);
    folders[folder] = folders[folder] || { files: 0, bytes: 0, look: 0 };
    folders[folder].files++; folders[folder].bytes += item.s;
    if (needsLook(item)) { folders[folder].look++; }
  });
  var open = S.pairs.filter(function (p) { return p.status === "open"; }).length;
  var tiles = el("div", { cls: "tiles" });
  [["Photos", photos], ["Videos", videos], ["Other files", others],
   ["Possible duplicates to decide", open], ["Set aside", aside], ["Need a look", look]]
    .forEach(function (pair) {
      tiles.appendChild(el("div", { cls: "tile" }, el("div", { cls: "value", text: count(pair[1]) }),
                           el("div", { cls: "label", text: pair[0] })));
    });
  box.appendChild(tiles);
  if (open) {
    box.appendChild(el("p", null, el("button", { type: "button", cls: "primary",
      on: { click: function () { show("pairs"); } } }, "Go through the possible duplicates")));
  }
  var table = el("table", null, el("caption", { text: "Files by folder" }));
  var head = el("tr", null, el("th", { scope: "col", text: "Folder" }),
                el("th", { scope: "col", cls: "num", text: "Files" }),
                el("th", { scope: "col", cls: "num", text: "Size" }),
                el("th", { scope: "col", cls: "num", text: "Need a look" }));
  table.appendChild(el("thead", null, head));
  var body = el("tbody");
  Object.keys(folders).sort().forEach(function (folder) {
    var open = el("button", { type: "button", text: folder, on: { click: function () {
      filters = { folder: folder, kind: "", look: "", text: "" }; page = 0; show("browse");
    } } });
    body.appendChild(el("tr", null, el("td", null, open),
                        el("td", { cls: "num", text: count(folders[folder].files) }),
                        el("td", { cls: "num", text: sizeText(folders[folder].bytes) }),
                        el("td", { cls: "num", text: count(folders[folder].look) })));
  });
  table.appendChild(body);
  box.appendChild(table);
  var runs = el("ul", { cls: "plain" });
  S.runs.forEach(function (run) {
    runs.appendChild(el("li", { text: run.started.replace("T", " ") + ", from " + run.source }));
  });
  box.appendChild(el("h3", { text: "Runs recorded here" }));
  box.appendChild(runs);
  box.appendChild(el("p", { cls: "muted", text:
    "Nothing is deleted from this page. A copy you do not keep is moved to " + S.holding +
    " inside the library and can be put back. Delete that folder yourself when you are sure." }));
}

/* ---- possible duplicates ---- */
function pairList() {
  return S.pairs.filter(function (p) {
    return pairShow === "all" || (pairShow === "open" ? p.status === "open" : p.status !== "open");
  });
}
function renderPairs() {
  var box = clear(byId("pairs"));
  var list = pairList();
  var open = S.pairs.filter(function (p) { return p.status === "open"; }).length;
  var choose = el("select", { id: "pair-show", on: { change: function () {
    pairShow = choose.value; pairAt = 0; renderPairs();
  } } });
  [["open", "To decide (" + count(open) + ")"],
   ["decided", "Decided or settled (" + count(S.pairs.length - open) + ")"],
   ["all", "All (" + count(S.pairs.length) + ")"]].forEach(function (option) {
    choose.appendChild(el("option", { value: option[0], text: option[1],
                                      selected: option[0] === pairShow }));
  });
  box.appendChild(el("div", { cls: "bar" }, el("label", null, "Show", choose)));
  if (!S.pairs.length) {
    box.appendChild(el("p", { text: "The runs recorded no possible duplicates." }));
    return;
  }
  if (!list.length) {
    box.appendChild(el("p", { text: pairShow === "open" ?
      "Every possible duplicate is decided." : "Nothing here yet." }));
    return;
  }
  if (pairAt >= list.length) { pairAt = list.length - 1; }
  if (pairAt < 0) { pairAt = 0; }
  var pair = list[pairAt];
  var a = S.items[pair.a], b = S.items[pair.b];
  var why = "Why both were kept: " + (pair.reason || "not recorded") +
    (pair.distance === null || pair.distance === undefined ? "" :
     " (visual difference " + pair.distance + " of 64)") + ".";
  box.appendChild(el("p", { text: "Pair " + count(pairAt + 1) + " of " + count(list.length) + ". " + why }));

  function side(item, other, letter) {
    var state = "";
    if (pair.decision === "both") { state = "Kept"; }
    else if (pair.decision) { state = pair.decision === letter ? "Kept" : "Set aside"; }
    else if (item.st === "aside") { state = "Set aside by another pair"; }
    else if (item.st === "missing") { state = "Not found in the library"; }
    var figure = el("figure", { cls: "side" + (state === "Kept" ? " kept" : (state ? " gone" : "")) });
    figure.appendChild(picture(item, "view", nameOf(item) + (letter === "a" ? ", left" : ", right")));
    var caption = el("figcaption");
    if (state) { caption.appendChild(el("p", { cls: "badge " + (state === "Kept" ? "kept" : "gone"), text: state })); }
    caption.appendChild(facts(item, other));
    figure.appendChild(caption);
    return figure;
  }
  var both = el("div", { cls: "pair", role: "group", "aria-label": "The two files" },
                side(a, b, "a"), side(b, a, "b"));

  var bar = el("div", { cls: "bar" });
  function action(label, handler, enabled, primary) {
    bar.appendChild(el("button", { type: "button", cls: primary ? "primary" : null,
                                   disabled: !enabled || busy, on: { click: handler } }, label));
  }
  var canDecide = pair.status === "open";
  action("Keep left (1)", function () { decide(pair, "a"); }, canDecide, true);
  action("Keep both (B)", function () { decide(pair, "both"); }, canDecide, false);
  action("Keep right (2)", function () { decide(pair, "b"); }, canDecide, true);
  action("Take back (Z)", function () { takeBack(pair); }, pair.status === "decided", false);
  action("Previous (P)", function () { pairAt--; renderPairs(); }, pairAt > 0, false);
  action("Next (N)", function () { pairAt++; renderPairs(); }, pairAt < list.length - 1, false);
  box.appendChild(bar);
  box.appendChild(both);
  box.appendChild(el("p", { cls: "muted", text:
    "Bold facts differ between the two. Keeping one moves the other to " + S.holding +
    "; nothing is deleted." }));
}
function applyChange(data) {
  data.pairs.forEach(function (p) { S.pairs[p.i].decision = p.decision; S.pairs[p.i].status = p.status; });
  data.items.forEach(function (i) { S.items[i.i].p = i.p; S.items[i.i].st = i.st; });
}
function decide(pair, keep) {
  if (busy || pair.status !== "open") { return; }
  busy = true; say("Working...");
  api("api/decide", { pair: pair.i, keep: keep }).then(function (data) {
    applyChange(data);
    say(keep === "both" ? "Kept both." :
        "Kept " + (keep === "a" ? "the left" : "the right") + " one; the other is in " + S.holding + ".");
  }).catch(function (error) { say(error.message, true); }).then(function () {
    busy = false;
    if (pairShow === "all") { pairAt++; }
    renderPairs();
  });
}
function takeBack(pair) {
  if (busy || pair.status !== "decided") { return; }
  busy = true; say("Working...");
  return api("api/restore", { pair: pair.i }).then(function (data) {
    applyChange(data);
    say("Taken back. Both files are in their places.");
  }).catch(function (error) { say(error.message, true); }).then(function () {
    busy = false; render();
  });
}

/* ---- all files ---- */
function matches(item) {
  if (item.st === "aside") { return false; }
  if (filters.folder && folderOf(item) !== filters.folder) { return false; }
  if (filters.kind && item.k !== filters.kind) { return false; }
  if (filters.look === "any" && !needsLook(item)) { return false; }
  if (filters.look === "metadata" && !item.n) { return false; }
  if (filters.look === "guess" && !(item.ds === "upload" || item.ds === "file time")) { return false; }
  if (filters.look === "pair" && !item.f) { return false; }
  if (filters.look === "missing" && item.st !== "missing") { return false; }
  if (filters.text) {
    var text = filters.text.toLowerCase();
    if (item.p.toLowerCase().indexOf(text) < 0 && (item.o || "").toLowerCase().indexOf(text) < 0) { return false; }
  }
  return true;
}
function renderBrowse() {
  var box = clear(byId("browse"));
  var folders = {};
  S.items.forEach(function (item) { if (item.st !== "aside") { folders[folderOf(item)] = true; } });
  function chooser(label, key, options) {
    var select = el("select", { on: { change: function () {
      filters[key] = select.value; page = 0; renderBrowse();
    } } });
    options.forEach(function (option) {
      select.appendChild(el("option", { value: option[0], text: option[1],
                                        selected: option[0] === filters[key] }));
    });
    return el("label", null, label, select);
  }
  var search = el("input", { type: "search", value: filters.text, "aria-label": "Name or album contains",
                             placeholder: "Name or album" });
  search.addEventListener("change", function () { filters.text = search.value; page = 0; renderBrowse(); });
  box.appendChild(el("div", { cls: "bar" },
    chooser("Folder", "folder", [["", "All folders"]].concat(Object.keys(folders).sort().map(
      function (folder) { return [folder, folder]; }))),
    chooser("Kind", "kind", [["", "All"], ["photo", "Photos"], ["video", "Videos"], ["other", "Other files"]]),
    chooser("Show", "look", [["", "Everything"], ["any", "Needs a look"],
      ["metadata", "Copied without new metadata"], ["guess", "Only a guessed date"],
      ["pair", "In a possible duplicate"], ["missing", "Not found in the library"]]),
    el("label", null, "Find", search)));
  var found = S.items.filter(matches);
  var pages = Math.max(1, Math.ceil(found.length / PER_PAGE));
  if (page >= pages) { page = pages - 1; }
  var from = page * PER_PAGE;
  var nav = el("div", { cls: "bar" },
    el("span", { text: count(found.length) + " files. Page " + (page + 1) + " of " + pages + "." }),
    el("button", { type: "button", disabled: page === 0, on: { click: function () { page--; renderBrowse(); } } }, "Previous page"),
    el("button", { type: "button", disabled: page >= pages - 1, on: { click: function () { page++; renderBrowse(); } } }, "Next page"));
  box.appendChild(nav);
  var grid = el("div", { cls: "grid" });
  found.slice(from, from + PER_PAGE).forEach(function (item) {
    var look = needsLook(item);
    var cell = el("button", { type: "button", cls: "cell", on: { click: function () { detail(item); } } },
      picture(item, "thumb", nameOf(item)),
      el("span", { cls: "name", text: nameOf(item) }),
      el("span", { cls: "sub", text: dateText(item) + ", from " + (item.o || "the top folder") }),
      look ? el("span", { cls: "sub badge look", text: look }) : null,
      item.f ? el("span", { cls: "sub", text: "In a possible duplicate" }) : null);
    grid.appendChild(cell);
  });
  box.appendChild(grid);
  if (!found.length) { box.appendChild(el("p", { text: "No file matches." })); }
}
function detail(item) {
  var dialog = clear(byId("detail"));
  dialog.appendChild(el("h2", { id: "detail-title", text: nameOf(item) }));
  if (item.st === "missing") {
    dialog.appendChild(el("p", { text: "This file is no longer in the library." }));
  } else if (item.k === "video") {
    dialog.appendChild(el("video", { src: "file/" + item.i, controls: true, preload: "metadata",
                                     "aria-label": nameOf(item) }));
  } else {
    dialog.appendChild(picture(item, "view", nameOf(item)));
  }
  dialog.appendChild(facts(item, null));
  var close = el("button", { type: "button", on: { click: function () { dialog.close(); } } }, "Close");
  dialog.appendChild(el("div", { cls: "bar" }, close));
  dialog.showModal();
  close.focus();
}

/* ---- set aside ---- */
function renderAside() {
  var box = clear(byId("aside"));
  var moved = S.pairs.filter(function (p) { return p.decision === "a" || p.decision === "b"; });
  box.appendChild(el("p", { text: count(moved.length) + " copies are in " + S.holding +
    ". Putting one back returns it to the folder it was in." }));
  moved.forEach(function (pair) {
    var gone = S.items[pair.decision === "a" ? pair.b : pair.a];
    var kept = S.items[pair.decision === "a" ? pair.a : pair.b];
    box.appendChild(el("div", { cls: "row" },
      picture(gone, "thumb", nameOf(gone)),
      el("div", { cls: "grow" }, el("div", { text: gone.p }),
         el("div", { cls: "muted", text: "Kept in its place: " + kept.p })),
      el("button", { type: "button", disabled: busy, on: { click: function () { takeBack(pair); } } }, "Put back")));
  });
}

/* ---- shell ---- */
function render() {
  if (!S) { return; }
  var open = S.pairs.filter(function (p) { return p.status === "open"; }).length;
  Array.prototype.forEach.call(document.querySelectorAll("nav.views button[data-view]"), function (button) {
    var name = button.getAttribute("data-view");
    if (name === view) { button.setAttribute("aria-current", "page"); } else { button.removeAttribute("aria-current"); }
    if (name === "pairs") { button.textContent = "Possible duplicates (" + count(open) + " to decide)"; }
    byId("view-" + name).hidden = name !== view;
  });
  if (view === "overview") { renderOverview(); }
  else if (view === "pairs") { renderPairs(); }
  else if (view === "browse") { renderBrowse(); }
  else { renderAside(); }
}
function show(name) { view = name; render(); byId("main").focus(); }

Array.prototype.forEach.call(document.querySelectorAll("nav.views button[data-view]"), function (button) {
  button.addEventListener("click", function () { show(button.getAttribute("data-view")); });
});
byId("finish").addEventListener("click", function () {
  if (stopped) { return; }
  api("api/stop", {}).then(function () {
    stopped = true;
    say("The review has stopped. You can close this tab. Run the review command again to continue.");
    byId("finish").disabled = true;
  }).catch(function (error) { say(error.message, true); });
});
document.addEventListener("keydown", function (event) {
  if (view !== "pairs" || !S || byId("detail").open || event.ctrlKey || event.altKey || event.metaKey) { return; }
  var tag = (event.target.tagName || "").toLowerCase();
  if (tag === "input" || tag === "select" || tag === "textarea") { return; }
  var list = pairList(), pair = list[pairAt], key = event.key.toLowerCase();
  if (!pair) { return; }
  if (key === "1") { decide(pair, "a"); }
  else if (key === "2") { decide(pair, "b"); }
  else if (key === "b") { decide(pair, "both"); }
  else if (key === "z") { takeBack(pair); }
  else if (key === "n" && pairAt < list.length - 1) { pairAt++; renderPairs(); }
  else if (key === "p" && pairAt > 0) { pairAt--; renderPairs(); }
  else { return; }
  event.preventDefault();
});

api("api/state").then(function (data) {
  S = data;
  byId("where").textContent = S.library;
  say("");
  render();
}).catch(function (error) { say("The library could not be loaded: " + error.message, true); });
</script>
</body>
</html>
"""
