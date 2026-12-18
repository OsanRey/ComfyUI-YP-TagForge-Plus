import { app } from "../../scripts/app.js";
import { TagCompleter } from "./completer/tag_completer.js";
import { api_post, mk_name, mkEl } from "./utils.js";
import { tagAtCursor, promptTagSet, applyTextareaText } from "./prompt_format.js";
import { localize } from "./locale.js";

const option = (key, fallback) => app.ui.settings.getSettingValue(mk_name(key), fallback);
const characterGroups = {
    variants: ["Character variants", "Варианты персонажа"],
    appearance: ["Appearance and clothing", "Характеристики внешности и одежды"],
    objects: ["Signature items and accessories", "Характерные предметы и аксессуары"],
    relations: ["Franchise and related characters", "Франшиза и связанные персонажи"],
    similar: ["Similar characters", "Похожие персонажи"],
    additional: ["Additional statistical associations", "Дополнительные статистические связи"],
};

function characterEvidence(evidence) {
    if (evidence.posts) {
        const { posts, ...basis } = evidence;
        return { textContent: localize("Wiki + posts", "Вики + статистика"),
            title: characterEvidence(basis).title + " " + characterEvidence(posts).title };
    }
    if (evidence.source === "dictionaryScope") return {
        textContent: localize("Dictionary", "Словарь"), title: localize("Franchise qualifier in the tag dictionary.", "Франшиза указана в словаре тегов."),
    };
    if (["wikiVariant", "wikiFranchise"].includes(evidence.source)) return {
        textContent: localize("Wiki", "Вики"), title: localize("Relationship recorded in the wiki.", "Связь указана в вики."),
    };
    if (evidence.source === "objectWiki") return {
        textContent: localize("Wiki", "Вики"),
        title: localize("The wiki describes this character using or wearing the item.",
            "Вики связывает предмет с персонажем в описании его использования или ношения."),
    };
    if (["objectBoth", "objectStatistics", "association"].includes(evidence.source)) return {
        textContent: evidence.source === "objectBoth" ? localize("Wiki + posts", "Вики + статистика")
            : localize("Shared posts", "По статистике"),
        title: localize(`Together in ${evidence.hits} posts. Character: ${evidence.total} posts. Related tag: ${evidence.tagTotal} posts.`,
            `Вместе в ${evidence.hits} публикациях. Всего с персонажем — ${evidence.total}, со связанным тегом — ${evidence.tagTotal}.`),
    };
    if (evidence.source === "wikiLink") return {
        textContent: localize("Wiki", "Вики"),
        title: localize("The character pages link directly to each other in at least one direction.",
            "Вики-страница одного персонажа прямо ссылается на другого."),
    };
    if (["wikiAndPosts", "coappearance"].includes(evidence.source)) return {
        textContent: evidence.source === "wikiAndPosts"
            ? localize("Wiki + posts", "Вики + статистика") : localize("Shared posts", "Вместе в публикациях"),
        title: localize(`Both characters tagged in ${evidence.hits} of ${evidence.total} posts with the selected character.`,
            `Оба персонажа отмечены в ${evidence.hits} из ${evidence.total} публикаций с выбранным персонажем.`),
    };
    if (evidence.source === "wiki") return {
        textContent: localize("Wiki", "Вики"),
        title: localize("Linked in the character’s appearance description.", "Указано в описании внешности персонажа."),
    };
    if (evidence.source === "sharedWiki") return {
        textContent: localize("Shared traits", "Общие признаки"),
        title: evidence.traits.join(", "),
    };
    const { hits, total, soloMinimum, solo } = evidence;
    let title = localize(`Tagged together in ${hits} of ${total} character posts.`,
        `Совместная разметка в ${hits} из ${total} публикаций с персонажем.`);
    if (soloMinimum) title += localize(` At least ${soloMinimum} of ${solo} solo posts, by overlap bounds.`,
        ` По пересечению частот — как минимум в ${soloMinimum} из ${solo} публикаций с тегом solo.`);
    return { textContent: localize("Inferred", "По статистике"), title };
}

export class PlusCompleter extends TagCompleter {
    setRelatedHeading(tag, translation, status, matchedTags = [tag], sites = {}) {
        const links = matchedTags.map(matchedTag => Object.hasOwn(sites, matchedTag) && !["danbooru", "e621"].includes(sites[matchedTag])
            ? mkEl("span", { textContent: matchedTag }) : mkEl("a.yp-tagforge-plus-source-link", {
            textContent: matchedTag === tag || matchedTags.length > 1 ? `📖 ${matchedTag}` : `📖 ${tag} → ${matchedTag}`,
            href: `https://${sites[matchedTag] === "e621" ? "e621.net" : "danbooru.donmai.us"}/wiki_pages/${encodeURIComponent(matchedTag)}`,
            target: "_blank", rel: "noopener noreferrer", title: localize("Open tag wiki page", "Открыть страницу тега"),
            onclick: event => event.stopPropagation(),
        }));
        const parts = [mkEl("span", { textContent: localize("Tags related to:", "Теги, связанные с:") })];
        if (matchedTags.length > 1) parts.push(mkEl("span", { textContent: `${tag} →` }));
        parts.push(...links);
        if (translation) parts.push(mkEl("span.yp-tagforge-plus-pill.yp-tagforge-plus-translation", { textContent: translation }));
        if (status) parts.push(mkEl("span", { textContent: status }));
        this.relatedHeader.replaceChildren(...parts);
    }
    handlePointerDown(event) {
        super.handlePointerDown(event);
        this.clickPointerListeners?.abort();
        this.clickGesture = null;
        if (event.isPrimary === false || event.button !== 0) return;

        const gesture = this.clickGesture = {
            pointerId: event.pointerId, clientX: event.clientX, clientY: event.clientY,
            released: false, dragged: false, canceled: false,
        };
        const listeners = this.clickPointerListeners = new AbortController();
        const options = { capture: true, signal: listeners.signal };
        const trackMovement = pointer => {
            if (pointer.pointerId === gesture.pointerId && this.movedFromPress(gesture, pointer)) {
                gesture.dragged = true;
            }
        };
        document.addEventListener("pointermove", trackMovement, options);
        document.addEventListener("pointerup", pointer => {
            if (pointer.pointerId !== gesture.pointerId) return;
            trackMovement(pointer);
            gesture.released = true;
            listeners.abort();
        }, options);
        document.addEventListener("pointercancel", pointer => {
            if (pointer.pointerId !== gesture.pointerId) return;
            gesture.canceled = true;
            listeners.abort();
        }, options);
    }
    movedFromPress(gesture, event) {
        return Math.hypot(event.clientX - gesture.clientX, event.clientY - gesture.clientY) >= 4;
    }
    removeEventListeners() {
        this.clickPointerListeners?.abort();
        super.removeEventListeners();
    }
    handleClick(event) {
        const gesture = this.clickGesture;
        this.clickGesture = null;
        this.clickPointerListeners?.abort();
        this.relatedRequest = (this.relatedRequest ?? 0) + 1;
        this.relatedMode = false;
        super.handleClick(event);
        // A click can reach the textarea without the full pointer event sequence.
        const moved = gesture && !gesture.released && event.detail > 0 && this.movedFromPress(gesture, event);
        if (gesture?.dragged || gesture?.canceled || moved || event.detail > 1 ||
            this.element.selectionStart !== this.element.selectionEnd ||
            !this.settings.enable || !option("relatedEnabled", true)) return;
        // A second press can start word-by-word selection from this click.
        this.relatedClickTimeout = setTimeout(() => {
            if (document.activeElement === this.element && this.element.selectionStart === this.element.selectionEnd) {
                return this.showRelated();
            }
        }, 300);
    }
    invalidateSearch() {
        clearTimeout(this.relatedClickTimeout);
        super.invalidateSearch();
    }
    handleInput(event) {
        this.relatedMode = false;
        this.relatedRequest = (this.relatedRequest ?? 0) + 1;
        this.relatedHeader?.remove();
        super.handleInput(event);
    }
    async update() {
        if (!this.settings.enable || this.relatedMode || document.activeElement !== this.element) return;
        return super.update();
    }
    handleKeyDown(event) {
        if (event.key === "Escape") clearTimeout(this.relatedClickTimeout);
        if (this.settings.enable && option("relatedEnabled", true) && event.ctrlKey && event.shiftKey && event.code === "Space") {
            event.preventDefault(); event.stopPropagation(); this.showRelated(); return;
        }
        super.handleKeyDown(event);
    }
    showDropdown(results, info) {
        if (!this.settings.enable || this.relatedMode || document.activeElement !== this.element) return;
        this.relatedHeader?.remove();
        super.showDropdown(results, { ...info, existingTags: promptTagSet(this.element.value, this.settings.artistPrefix) });
    }
    async showRelated() {
        clearTimeout(this.relatedClickTimeout);
        const range = tagAtCursor(this.element.value, this.element.selectionStart);
        if (!range) return;
        const prefix = String(this.settings.artistPrefix ?? "").toLowerCase().replace(/\s+/g, "_");
        if (prefix && range.tag.startsWith(prefix)) range.tag = range.tag.slice(prefix.length);
        if (!range.tag) return;
        this.relatedMode = true;
        const request = this.relatedRequest = (this.relatedRequest ?? 0) + 1;
        const snapshot = this.element.value;
        const current = () => this.settings.enable && request === this.relatedRequest && this.element.value === snapshot
            && document.activeElement === this.element;
        this.relatedHeader?.remove();
        this.relatedHeader = mkEl("div.yp-tagforge-plus-related-heading");
        this.setRelatedHeading(range.tag, "", localize("Loading…", "Загрузка…"));
        this.dropdownController.dropdown.prepend(this.relatedHeader);
        this.dropdownController.show([], this.helper.getCursorOffset());
        try {
            const mode = option("relatedAlgorithm", "statistical");
            const data = await api_post("related", { tag: range.tag, limit: option("relatedCount", 20), mode });
            if (!current()) return;
            if (data.error) throw new Error(data.error);
            const results = data.results ?? [];
            const matchedTags = data.matchedTags?.length ? data.matchedTags : [data.matchedTag ?? range.tag];
            const info = { term: "", customPrefixes: [], categoryFilters: [], existingTags: promptTagSet(snapshot, this.settings.artistPrefix) };
            const items = this.dropdownRenderer.createDropdownItems(results, info, (event, result) => {
                if (event.target.closest?.(".yp-tagforge-plus-wikiLink, .yp-tagforge-plus-group-heading")) return;
                if (this.element.value !== snapshot) return this.dropdownController.hide();
                const candidate = String(result.value).trim().replace(/\s+/g, "_").toLowerCase();
                const existing = [...snapshot.matchAll(/[^,\n]+/g)].find(match =>
                    promptTagSet(match[0], this.settings.artistPrefix).has(candidate));
                this.element.focus();
                if (existing) {
                    this.element.setSelectionRange(existing.index, existing.index + existing[0].length);
                } else {
                    const value = this.textProcessor.processTagValue(result, info);
                    const before = snapshot.slice(0, range.end).trimEnd();
                    const after = snapshot.slice(range.end);
                    const suffix = after.startsWith(",") ? after.replace(/^,\s*/, ", ") : `, ${after}`;
                    applyTextareaText(this.element, `${before}, ${value}${suffix}`);
                    this.element.setSelectionRange(before.length + 2 + value.length + 2, before.length + 2 + value.length + 2);
                }
                this.relatedRequest++;
                this.dropdownController.hide();
            });
            const headings = new Map();
            results.forEach((result, index) => {
                if (characterGroups[result.group]) {
                    if (result.group !== results[index - 1]?.group) {
                        headings.set(items[index], mkEl("div.yp-tagforge-plus-group-heading", {
                            textContent: localize(...characterGroups[result.group]),
                        }));
                    }
                    if (result.evidence) items[index].append(mkEl("span.yp-tagforge-plus-pill",
                        characterEvidence(result.evidence)));
                    return;
                }
                items[index].append(mkEl("span.yp-tagforge-plus-pill", {
                    textContent: `${(result.similarity * 100).toFixed(2)}%`,
                    title: mode === "semantic"
                        ? localize("Semantic ranking score based on wiki links, keywords and aliases.",
                            "Оценка смысловой близости по вики-ссылкам, ключевым словам и псевдонимам.")
                        : matchedTags.length > 1 && result.sourceTag
                        ? localize(`Jaccard similarity to ${result.sourceTag}.`, `Сходство по Жаккару с тегом ${result.sourceTag}.`)
                        : localize("Jaccard similarity based on shared posts. Ranking also accounts for tag frequency.",
                            "Сходство по Жаккару рассчитано по общим публикациям. Порядок также учитывает частоту тегов."),
                }));
            });
            const status = results.length ? `· ${results.length}` : localize("No related tags found", "Связанные теги не найдены");
            this.setRelatedHeading(range.tag, data.translate, status, matchedTags, data.sourceSites);
            this.dropdownController.show(items, this.helper.getCursorOffset(), headings);
        } catch (error) {
            if (current()) {
                this.relatedHeader.textContent = localize("Could not load related tags", "Не удалось загрузить связанные теги");
                this.relatedHeader.title = error.message;
            }
        }
    }
    dismissDropdown() {
        this.relatedRequest = (this.relatedRequest ?? 0) + 1;
        this.relatedMode = false;
        this.relatedHeader?.remove();
        super.dismissDropdown();
    }
}
