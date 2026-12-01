import { mkEl } from "./utils.js";
import { localize } from "./locale.js";
import { applyTextareaText, promptTagSet } from "./prompt_format.js";

const storageKey = "yp.TagForgePlus.tagLibrary";

export function openTagLibrary(field, prefix, delimiter, addSpace) {
    const title = localize("Favorite tags and sets", "Избранные теги и наборы");
    const dialog = mkEl("dialog.yp-tagforge-library", { "aria-label": title });
    const selection = field.value.slice(field.selectionStart, field.selectionEnd);
    const name = mkEl("input", { placeholder: localize("Name", "Название"), "aria-label": localize("Name", "Название") });
    const content = mkEl("textarea", { placeholder: localize("Tags, separated by commas", "Теги через запятую"),
        "aria-label": localize("Tags", "Теги") });
    content.value = selection || field.value;
    const list = mkEl("div");
    const status = mkEl("div", { role: "status" });
    function read() {
        return new Map(JSON.parse(localStorage.getItem(storageKey) || "[]"));
    }
    function action(label, callback) {
        return mkEl("button", { type: "button", textContent: label, onclick: () => {
            try { callback(); } catch (error) { status.textContent = error.message; }
        } });
    }
    function render() {
        list.replaceChildren();
        for (const [label, tags] of read()) {
            const insert = action(label, () => {
                const seen = promptTagSet(field.value, prefix);
                const additions = tags.split(/[,\n]/).map(tag => tag.trim()).filter(tag => {
                    if (!tag) return false;
                    const keys = promptTagSet(tag, prefix);
                    if (!keys.size) keys.add(tag);
                    if ([...keys].some(key => seen.has(key))) return false;
                    keys.forEach(key => seen.add(key));
                    return true;
                });
                if (additions.length) {
                    const sep = delimiter + (addSpace ? " " : "");
                    const before = field.value.trimEnd();
                    const join = before && (!delimiter || !before.endsWith(delimiter)) ? sep : before && addSpace ? " " : "";
                    applyTextareaText(field, before + join + additions.join(sep) + sep);
                }
                dialog.close();
            });
            const remove = action(localize("Remove", "Удалить"), () => {
                const entries = read(); entries.delete(label);
                localStorage.setItem(storageKey, JSON.stringify([...entries])); render();
            });
            list.append(mkEl("div", { title: tags }, [insert, remove]));
        }
    }
    const save = action(localize("Save", "Сохранить"), () => {
        if (!content.value.trim()) return;
        const label = name.value.trim() || content.value.trim();
        const entries = read(); entries.set(label, content.value.trim());
        localStorage.setItem(storageKey, JSON.stringify([...entries])); render();
    });
    dialog.append(mkEl("h3", { textContent: title }), list, name, content, save,
        action(localize("Close", "Закрыть"), () => dialog.close()), status);
    dialog.addEventListener("close", () => { dialog.remove(); field.focus(); }, { once: true });
    document.body.append(dialog);
    dialog.showModal();
    try { render(); } catch (error) { status.textContent = error.message; }
}
