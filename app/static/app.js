// Tool definitions drive both the menu and the form, so adding a tool
// on the backend only needs one new entry here.
const TOOLS = [
  { id: "merge", name: "Merge", desc: "Combine several PDFs into one, in the order selected.",
    multiple: true, accept: ".pdf", field: "files", options: [] },
  { id: "split", name: "Split", desc: "One PDF per range. Example: 1-3,4,5-",
    accept: ".pdf", field: "file",
    options: [{ name: "ranges", label: "Page ranges", placeholder: "1-3,4,5-", required: true }] },
  { id: "compress", name: "Compress", desc: "Shrink file size by recompressing images and streams.",
    accept: ".pdf", field: "file",
    options: [{ name: "quality", label: "Image quality (10-95)", type: "number", value: 60 }] },
  { id: "rotate", name: "Rotate", desc: "Rotate all pages, or only the ranges you list.",
    accept: ".pdf", field: "file",
    options: [
      { name: "degrees", label: "Degrees", type: "select", choices: ["90", "180", "270"] },
      { name: "pages", label: "Pages (blank = all)", placeholder: "1,3-4" } ] },
  { id: "reorder", name: "Reorder", desc: "Rebuild pages in a new order. Example: 3,1,2 or 10-1 to reverse.",
    accept: ".pdf", field: "file",
    options: [{ name: "order", label: "New page order", placeholder: "3,1,2", required: true }] },
  { id: "watermark", name: "Watermark", desc: "Stamp diagonal text across every page.",
    accept: ".pdf", field: "file",
    options: [
      { name: "text", label: "Text", placeholder: "CONFIDENTIAL", required: true },
      { name: "opacity", label: "Opacity (0-1)", type: "number", value: 0.15, step: 0.05 } ] },
  { id: "pdf-to-images", name: "PDF → Images", desc: "Render every page as an image (ZIP).",
    accept: ".pdf", field: "file",
    options: [
      { name: "fmt", label: "Format", type: "select", choices: ["png", "jpeg"] },
      { name: "dpi", label: "DPI", type: "number", value: 150 } ] },
  { id: "images-to-pdf", name: "Images → PDF", desc: "One page per image, in the order selected.",
    multiple: true, accept: "image/*", field: "files", options: [] },
  { id: "ai/extract", name: "AI Extract", ai: true,
    desc: "Pull fields out of a PDF as JSON. Pick a preset, list your own fields, or both. Scanned PDFs work too.",
    accept: ".pdf", field: "file",
    options: [
      { name: "preset", label: "Preset", type: "select", choices: ["", "invoice", "receipt", "resume", "contract"] },
      { name: "fields", label: "Extra fields (comma-separated)", placeholder: "po_number, payment_terms" } ] },
  { id: "ai/summarize", name: "AI Summary", ai: true,
    desc: "Summarise a PDF. Only what the document says.",
    accept: ".pdf", field: "file",
    options: [{ name: "length", label: "Length", type: "select", choices: ["short", "detailed"] }] },
];

const nav = document.getElementById("tools");
const panel = document.getElementById("panel");
const form = document.getElementById("tool-form");
const fileInput = document.getElementById("files");
const optionsEl = document.getElementById("options");
const statusEl = document.getElementById("status");
const dropLabel = document.getElementById("drop-label");
let current = null;

const resultEl = document.getElementById("result");
const resultPre = document.getElementById("result-text");
let aiEnabled = true;

for (const tool of TOOLS) {
  const btn = document.createElement("button");
  btn.type = "button";
  btn.textContent = tool.name;
  if (tool.ai) btn.classList.add("ai");
  btn.onclick = () => select(tool, btn);
  nav.appendChild(btn);
}

function select(tool, btn) {
  current = tool;
  nav.querySelectorAll("button").forEach(b => b.classList.toggle("active", b === btn));
  panel.hidden = false;
  document.getElementById("tool-title").textContent = tool.name;
  document.getElementById("tool-desc").textContent = tool.desc;
  fileInput.value = "";
  fileInput.multiple = !!tool.multiple;
  fileInput.accept = tool.accept;
  dropLabel.textContent = tool.multiple ? "Choose files" : "Choose a file";
  statusEl.textContent = tool.ai && !aiEnabled
    ? "AI is off on this server. Set ANTHROPIC_API_KEY to enable it." : "";
  resultEl.hidden = true;
  optionsEl.innerHTML = "";
  for (const opt of tool.options) {
    const label = document.createElement("label");
    label.textContent = opt.label;
    let input;
    if (opt.type === "select") {
      input = document.createElement("select");
      for (const c of opt.choices) input.add(new Option(c || "(none)", c));
    } else {
      input = document.createElement("input");
      input.type = opt.type || "text";
      if (opt.value !== undefined) input.value = opt.value;
      if (opt.step) input.step = opt.step;
      if (opt.placeholder) input.placeholder = opt.placeholder;
    }
    input.name = opt.name;
    input.required = !!opt.required;
    label.appendChild(input);
    optionsEl.appendChild(label);
  }
}

fileInput.addEventListener("change", () => {
  const n = fileInput.files.length;
  dropLabel.textContent = n ? Array.from(fileInput.files).map(f => f.name).join(", ") : "Choose files";
});

form.addEventListener("submit", async (e) => {
  e.preventDefault();
  if (!current || !fileInput.files.length) { statusEl.textContent = "Pick a file first."; return; }
  const data = new FormData();
  for (const f of fileInput.files) data.append(current.field, f);
  optionsEl.querySelectorAll("input, select").forEach(i => data.append(i.name, i.value));
  statusEl.textContent = current.ai ? "Reading the document… this can take 10-30 seconds." : "Working…";
  resultEl.hidden = true;
  try {
    const res = await fetch(`/api/${current.id}`, { method: "POST", body: data });
    if (!res.ok) {
      const err = await res.json().catch(() => ({}));
      throw new Error(typeof err.detail === "string" ? err.detail : `Request failed (${res.status})`);
    }
    if ((res.headers.get("Content-Type") || "").includes("application/json")) {
      const body = await res.json();
      resultPre.textContent = body.summary !== undefined ? body.summary : JSON.stringify(body, null, 2);
      resultEl.hidden = false;
      statusEl.textContent = "Done.";
      return;
    }
    const blob = await res.blob();
    const name = (res.headers.get("Content-Disposition") || "").match(/filename="(.+)"/)?.[1] || "result";
    const a = document.createElement("a");
    a.href = URL.createObjectURL(blob);
    a.download = name;
    a.click();
    URL.revokeObjectURL(a.href);
    const orig = res.headers.get("X-Original-Size"), comp = res.headers.get("X-Compressed-Size");
    statusEl.textContent = orig && comp
      ? `Done: ${(orig / 1024).toFixed(0)} KB → ${(comp / 1024).toFixed(0)} KB`
      : "Done. Download started.";
  } catch (err) {
    statusEl.textContent = err.message;
  }
});

document.getElementById("copy").onclick = async () => {
  await navigator.clipboard.writeText(resultPre.textContent);
  statusEl.textContent = "Copied.";
};

fetch("/api/health").then(r => r.json()).then(h => {
  aiEnabled = !!h.ai_enabled;
  if (!aiEnabled) nav.querySelectorAll("button.ai").forEach(b => b.title = "AI is off on this server");
}).catch(() => {});

select(TOOLS[0], nav.querySelector("button"));
