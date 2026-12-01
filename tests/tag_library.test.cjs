const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

function element(type, attributes = {}, children = []) {
    return { type, ...attributes, children,
        append(...items) { this.children.push(...items); },
        replaceChildren() { this.children = []; },
        addEventListener(name, fn) { this[name + "Handler"] = fn; },
        showModal() {}, remove() {}, close() { this.closeHandler(); },
    };
}
const storage = new Map(), body = element("body");
const field = { value: "solo, blue eyes", selectionStart: 6, selectionEnd: 15, focus() {} };
const context = { document: { body }, mkEl: element, localize: english => english,
    localStorage: { getItem: key => storage.get(key), setItem: (key, value) => storage.set(key, value) } };
vm.createContext(context);
for (const name of ["prompt_format", "tag_library"]) {
    vm.runInContext(fs.readFileSync(path.join(__dirname, "../web", name + ".js"), "utf8")
        .replace(/^import .*;\s*/gm, "").replace(/export /g, ""), context);
}
context.applyTextareaText = (target, value) => { target.value = value; };
function open() {
    context.openTagLibrary(field, "@", ",", true);
    return body.children.at(-1).children;
}
const [, , name, content, save] = open();
assert.equal(content.value, "blue eyes");
name.value = "Portrait";
content.value = "blue_eyes, soft light, soft_light";
save.onclick();
const [, list] = open();
assert.equal(list.children.length, 1);
const [insert, remove] = list.children[0].children;
insert.onclick();
assert.equal(field.value, "solo, blue eyes, soft light, ");
remove.onclick();
assert.equal(open()[1].children.length, 0);
