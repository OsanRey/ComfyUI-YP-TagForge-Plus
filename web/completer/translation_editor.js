import { mkEl, api_post } from "../utils.js";
import { localize } from "../locale.js";

export function addTranslationEditor(item, result) {
    if (!result.value || !["danbooru", "e621"].includes(result.site)) return;
    const pencil = mkEl("button.yp-tagforge-plus-edit-translation", {
        type: "button", textContent: "✎", title: localize("Edit dictionary translation", "Изменить перевод в словаре"),
        "aria-label": localize(`Edit translation for ${result.value}`, `Изменить перевод тега ${result.value}`),
        onmousedown: event => { event.preventDefault(); event.stopPropagation(); },
        onclick: event => { event.stopPropagation(); openEditor(); },
    });
    item.append(pencil);
    function openEditor() {
        if (item.querySelector(".yp-tagforge-plus-translation-editor")) return;
        const dictionary = result.dictionary;
        let resetRequested = false;
        const previousFocus = document.activeElement;
        const input = mkEl("input", { type: "text", title: dictionary, value: result.translate ?? "", maxlength: "2000",
            "aria-label": localize(`Translation for ${result.value}`, `Перевод тега ${result.value}`) });
        const error = mkEl("span.yp-tagforge-plus-edit-error", { role: "status" });
        const close = () => { form.remove(); previousFocus?.focus({ preventScroll: true }); resize(); };
        const save = mkEl("button", { type: "submit", textContent: "✓", title: localize("Save", "Сохранить") });
        const cancel = mkEl("button", { type: "button", textContent: "×", title: localize("Cancel", "Отмена"), onclick: close });
        const reset = mkEl("button", { type: "button", textContent: "↶",
            title: localize("Restore base translation", "Вернуть базовый перевод"),
            onclick: () => { if (!save.disabled) { resetRequested = true; form.requestSubmit(); } } });
        const form = mkEl("form.yp-tagforge-plus-translation-editor", {
            onclick: event => event.stopPropagation(),
            onmousedown: event => event.stopPropagation(),
            onkeydown: event => {
                event.stopPropagation();
                if (event.key === "Escape") { event.preventDefault(); if (!save.disabled) close(); }
            },
            onsubmit: async event => {
                event.preventDefault(); event.stopPropagation();
                if (save.disabled) return;
                save.disabled = true; cancel.disabled = true; input.disabled = true; error.textContent = "";
                try {
                    const data = await api_post("save_translation", { tag: result.value, translation: input.value, dictionary, reset: resetRequested });
                    result.translate = data.translation;
                    const labels = [...item.querySelectorAll(".yp-tagforge-plus-translation")];
                    const label = mkEl("span.yp-tagforge-plus-pill.yp-tagforge-plus-translation", {
                        textContent: result.translate,
                    });
                    if (labels.length) labels[0].replaceWith(label);
                    else item.querySelector(".yp-tagforge-plus-text").after(label);
                    labels.slice(1).forEach(old => old.remove());
                    close();
                } catch (failure) {
                    resetRequested = false;
                    error.textContent = translationErrorMessage(failure);
                    error.title = failure.message;
                    save.disabled = false; cancel.disabled = false; input.disabled = false;
                    input.focus(); resize();
                }
            },
        }, [input, save, cancel, error, reset]);
        item.append(form);
        input.focus(); input.select(); resize();
    }
    function resize() {
        item.dispatchEvent(new CustomEvent("yp-translation-resize", { bubbles: true }));
    }
}

function translationErrorMessage(error) {
    switch (error.code) {
        case "translation_dictionary_required":
            return localize("Select a translation dictionary in settings first.", "Сначала выберите словарь перевода в настройках.");
        case "dictionary_changed":
            return localize("Dictionary changed. Reopen suggestions.", "Словарь изменился. Откройте подсказки заново.");
        case "invalid_translation":
            return localize("Invalid tag or translation.", "Неверный тег или перевод.");
        default:
            return localize("Could not save the translation.", "Не удалось сохранить перевод.");
    }
}
