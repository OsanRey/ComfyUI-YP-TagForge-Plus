import { app } from "../../scripts/app.js";
import { api } from "../../scripts/api.js";
import { mkEl, mk_endpoint, mk_name, api_get, api_post } from "./utils.js";
import { TagCompleter } from "./completer/tag_completer.js";
import { defaultLanguage, languageSettingKey, localize } from "./locale.js";

const sections = {
    general: ["General", "Общие"],
    files: ["Tag files", "Файлы тегов"],
    completion: ["Autocomplete", "Автодополнение"],
    sources: ["Sources", "Источники"],
    size: ["Popup size", "Размер окна"],
    formatting: ["Prompt formatting", "Форматирование промпта"],
    related: ["Related tags", "Связанные теги"],
};

function setting(key, section, labels, definition, tooltip) {
    return {
        id: mk_name(key),
        ...definition,
        // ComfyUI reads this metadata reactively from its settings store.
        get name() { return localize(...labels); },
        get category() { return ["YP TagForge Plus", localize(...sections[section]), this.name]; },
        get tooltip() { return tooltip && localize(...tooltip); },
    };
}

const noFile = () => ({ value: "None", text: localize("None", "Нет") });

async function selectFile(route, filename) {
    try {
        return await api_post(route, { filename });
    } catch (error) {
        app.extensionManager?.toast?.add({ severity: "error", summary: filename, detail: error.message, life: 8000 });
        throw error;
    }
}

export const settings = {
    getList() {
        return Object.values(this).filter(value => typeof value === "object");
    },

    async load() {
        try {
            const mainFiles = await api_get("get_main_files");
            const extraFiles = await api_get("get_extra_files");
            const translateFiles = (await api_get("get_translate_files")).filter(file => file !== "None");

            this.mainFile.options = mainFiles;
            this.mainFile.defaultValue = mainFiles.includes("danbooru_e621_merged.csv") ? "danbooru_e621_merged.csv" : mainFiles[0] ?? "";

            this.extraFile.files = extraFiles;
            this.extraFile.defaultValue = extraFiles[0] ?? "None";

            this.translateFile.files = translateFiles;
            this.translateFile.defaultValue = translateFiles.includes("Ru_translated.csv") ? "Ru_translated.csv" : "None";
        } catch (error) {
            console.warn("[TagComplete] Failed to load settings:", error);
        }
    },

    language: setting(languageSettingKey, "general", ["Interface language", "Язык интерфейса"], {
        type: "combo",
        defaultValue: defaultLanguage,
        options: [
            { text: "English", value: "en" },
            { text: "Русский", value: "ru" },
        ],
    }, ["Changes the language of YP TagForge Plus. Select the tag translation dictionary separately.",
        "Меняет язык интерфейса YP TagForge Plus. Словарь перевода тегов выбирается отдельно."]),

    enable: setting("enable", "general", ["Enable extension", "Включить расширение"], {
        type: "boolean",
        defaultValue: true,
        onChange: async value => {
            TagCompleter.updateSetting("enable", value);
            await api_post("toggle_enable", { value });
        },
    }),

    mainFile: setting("mainTagsFile", "files", ["Main tag file", "Основной файл тегов"], {
        type: "combo",
        defaultValue: "",
        options: [],
        onChange: filename => selectFile("load_main", filename),
    }),

    extraFile: setting("extraTagsFile", "files", ["Additional tag file", "Дополнительный файл тегов"], {
        type: "combo",
        defaultValue: "None",
        files: [],
        options: () => [noFile(), ...settings.extraFile.files],
        onChange: filename => selectFile("load_extra", filename),
    }),

    translateFile: setting("translateFile", "files", ["Translation dictionary", "Словарь перевода тегов"], {
        type: "combo",
        defaultValue: "None",
        files: [],
        options: () => [noFile(), ...settings.translateFile.files],
        onChange: filename => selectFile("load_translate", filename),
    }),

    dictionaryTools: setting("dictionaryTools", "files", ["Dictionary diagnostics and export", "Диагностика словарей и экспорт"], {
        type: () => {
            const report = mkEl("pre", { role: "status" });
            const check = mkEl("button", { type: "button", textContent: localize("Check dictionaries", "Проверить словари"),
                onclick: async () => {
                    try {
                        const status = await api_get("dictionary_status");
                        report.textContent = Object.entries(status).map(([kind, info]) =>
                            [kind, info.filename, info.count == null ? "" : localize("Rows: ", "Строк: ") + info.count,
                                info.seconds == null ? "" : info.seconds + localize(" s", " с"), info.error]
                                .filter(value => value != null && value !== "").join(" · ")).join("\n")
                            || localize("No dictionaries loaded", "Словари не загружены");
                    } catch (error) { report.textContent = error.message; }
                } });
            const download = mkEl("button", { type: "button", textContent: localize("Export edits (CSV)", "Экспорт правок (CSV)"),
                onclick: async () => {
                    try {
                        const response = await api.fetchApi(mk_endpoint("export_translations"));
                        if (!response.ok) throw Error((await response.json()).error);
                        const url = URL.createObjectURL(await response.blob());
                        mkEl("a", { href: url, download: "tagforge-edits.csv" }).click();
                        setTimeout(() => URL.revokeObjectURL(url), 1000);
                    } catch (error) { report.textContent = error.message; }
                } });
            return mkEl("div", {}, [check, download, report]);
        },
    }),

    delimiter: setting("delimiter", "completion", ["Tag separator", "Разделитель тегов"], {
        type: "combo",
        defaultValue: ",",
        options: () => [
            { text: localize("Comma (,)", "Запятая (,)"), value: "," },
            { text: localize("Period (.)", "Точка (.)"), value: "." },
            { text: localize("None", "Без разделителя"), value: "" },
        ],
        onChange: value => TagCompleter.updateSetting("delimiter", value),
    }),

    addSpace: setting("insertSpace", "completion", ["Add a space after the separator", "Добавлять пробел после разделителя"], {
        type: "boolean",
        defaultValue: true,
        onChange: value => TagCompleter.updateSetting("addSpace", value),
    }),

    suggestionCount: setting("suggestionCount", "completion", ["Maximum suggestions", "Максимум подсказок"], {
        type: "slider",
        defaultValue: 20,
        attrs: { min: 0, max: 200, step: 1 },
        onChange: value => api_post("set_suggestion_count", { value }),
    }, ["Set to 0 to show all matches.", "Укажите 0, чтобы показывать все совпадения."]),

    wikiLink: setting("wikiLink", "completion", ["Link to tag wiki", "Ссылка на страницу тега"], {
        type: "boolean",
        defaultValue: true,
        onChange: value => TagCompleter.updateSetting("wikiLink", value),
    }, ["Show a book icon that opens the tag’s wiki page.", "Показывает значок книги со ссылкой на страницу тега."]),

    artistPrefix: setting("artistPrefix", "completion", ["Artist tag prefix", "Префикс тегов художников"], {
        type: "text",
        defaultValue: "@",
        onChange: value => TagCompleter.updateSetting("artistPrefix", String(value ?? "")),
    }, ["Add this prefix when inserting an artist tag. Leave blank to disable it.",
        "Добавляется при вставке тега художника. Оставьте поле пустым, чтобы отключить префикс."]),

    replaceUnderbar: setting("replaceUnderbar", "completion", ["Replace underscores with spaces", "Заменять подчёркивания пробелами"], {
        type: "boolean",
        defaultValue: true,
        onChange: value => TagCompleter.updateSetting("replaceUnderbar", value),
    }),

    delay: setting("completionDelay", "completion", ["Suggestion delay (ms)", "Задержка показа подсказок (мс)"], {
        type: "slider",
        defaultValue: 50,
        attrs: { min: 0, max: 200, step: 10 },
        onChange: value => TagCompleter.updateSetting("delay", value),
    }),

    restrictAlias: setting("restrict Alias", "completion", ["Show aliases only on exact matches", "Показывать синонимы только при точном совпадении"], {
        type: "boolean",
        defaultValue: false,
        onChange: value => api_post("set_restrict_alias", { value }),
    }),

    embeddings: setting("enableEmbeddings", "sources", ["Suggest embeddings", "Предлагать эмбеддинги"], {
        type: "boolean",
        defaultValue: false,
        onChange: value => api_post("load_embeddings", { value }),
    }),

    loras: setting("enableLoras", "sources", ["Suggest LoRAs", "Предлагать LoRA"], {
        type: "boolean",
        defaultValue: false,
        onChange: value => api_post("load_loras", { value }),
    }),

    wildcards: setting("enableWildcards", "sources", ["Suggest wildcards", "Предлагать вайлдкарды"], {
        type: "boolean",
        defaultValue: true,
        onChange: value => api_post("load_wildcards", { value }),
    }),

    dropdownWidth: setting("dropdownWidth", "size", ["Tag popup width (px)", "Ширина окна тегов (пикс.)"], {
        type: "slider",
        defaultValue: 720,
        attrs: { min: 320, max: 1600, step: 20 },
        onChange: value => TagCompleter.updateSetting("dropdownWidth", Number(value)),
    }),

    formatEnabled: setting("formatEnabled", "formatting", ["Enable prompt formatting", "Включить форматирование промпта"], {
        type: "boolean",
        defaultValue: true,
    }),

    formatOnBlur: setting("formatOnBlur", "formatting", ["Format when leaving the prompt field", "Форматировать при выходе из поля промпта"], {
        type: "boolean",
        defaultValue: true,
    }),

    trailingComma: setting("trailingComma", "formatting", ["Add a comma and space at the end of each line", "Добавлять запятую и пробел в конце каждой строки"], {
        type: "boolean",
        defaultValue: true,
    }),

    trimSpaces: setting("trimSpaces", "formatting", ["Remove leading and trailing blank lines", "Удалять пустые строки в начале и конце промпта"], {
        type: "boolean",
        defaultValue: true,
    }),

    relatedEnabled: setting("relatedEnabled", "related", ["Show related tags on click", "Показывать связанные теги по клику"], {
        type: "boolean",
        defaultValue: true,
    }),

    relatedAlgorithm: setting("relatedAlgorithm", "related", ["Related tag selection", "Режим подбора связанных тегов"], {
        type: "combo",
        defaultValue: "statistical",
        options: () => [
            { value: "statistical", text: localize("Statistical", "Статистический") },
            { value: "semantic", text: localize("Semantic", "Семантический") },
        ],
    }),

    relatedCount: setting("relatedCount", "related", ["Maximum related tags", "Максимум связанных тегов"], {
        type: "slider",
        defaultValue: 20,
        attrs: { min: 5, max: 100, step: 5 },
    }),
};
