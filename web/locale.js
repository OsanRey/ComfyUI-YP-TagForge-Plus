import { app } from "../../scripts/app.js";
import { mk_name } from "./utils.js";

export const languageSettingKey = "interfaceLanguage";
const languageSettingId = mk_name(languageSettingKey);

export function defaultLanguage() {
    const locale = app.ui?.settings?.getSettingValue("Comfy.Locale") || globalThis.navigator?.language;
    return /^ru(?:[-_]|$)/i.test(locale ?? "") ? "ru" : "en";
}

export function localize(english, russian) {
    const language = app.ui?.settings?.getSettingValue(languageSettingId) ?? defaultLanguage();
    return language === "ru" ? russian : english;
}
