const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const context = {};
vm.createContext(context);
vm.runInContext(fs.readFileSync(path.join(__dirname, '../web/completer/dropdown_layout.js'), 'utf8').replace(/export /g, ''), context);
const calculate = (extra = {}) => context.dropdownLayout({ position: { top: 100, left: 100 },
    viewportWidth: 1200, viewportHeight: 900, width: 600, headerHeight: 32, contentHeight: 400, ...extra });
const standard = calculate();
assert.equal(standard.width, 600);
assert.equal(standard.listHeight, 400, 'show every requested row when it fits on screen');
assert.equal(calculate({ width: 1000 }).width, 1000);
assert.equal(calculate({ contentHeight: 600 }).listHeight, 600, 'more tags must make a taller popup');
assert.equal(calculate({ contentHeight: 2000 }).listHeight + 34, 790, 'only the screen edge limits height');
const bottom = calculate({ position: { top: 850, left: 1100 } });
assert.equal(bottom.left, 590, 'wide popup must be moved away from the right edge');
assert.ok(bottom.top < 850 && bottom.top + bottom.listHeight + 34 < 850, 'open above caret when near bottom');
const narrow = calculate({ viewportWidth: 360, width: 1200 });
assert.equal(narrow.width, 340);
assert.equal(narrow.left, 10);
const short = calculate({ contentHeight: 40 });
assert.equal(short.listHeight, 40, 'do not add empty vertical space to short lists');
const scroll = calculate({ scrollY: 500, scrollX: 20, position: { top: 600, left: 120 } });
assert.equal(scroll.top, 600);
assert.equal(scroll.left, 120);
const updates = [];
context.mk_name = x => x;
context.TagCompleter = { updateSetting: (...args) => updates.push(args) };
const values = new Map([['Comfy.Locale', 'ru-RU']]);
context.app = { ui: { settings: { getSettingValue: key => values.get(key) } } };
context.api_get = async route => ({ get_main_files: ['danbooru_e621_merged.csv'],
    get_extra_files: ['extra.csv'], get_translate_files: ['None', 'Ru_translated.csv'] })[route];
vm.runInContext(fs.readFileSync(path.join(__dirname, '../web/locale.js'), 'utf8')
    .replace(/^import .*;\s*/gm, '').replace(/export /g, ''), context);
vm.runInContext(fs.readFileSync(path.join(__dirname, '../web/settings.js'), 'utf8').replace(/^import .*;\s*/gm, '').replace(/export /g, '')
    + '\nglobalThis.definitions = settings;', context);
context.definitions.dropdownWidth.onChange(880);
assert.equal(context.definitions.dropdownMaxHeight, undefined, 'remove the pixel-height setting');
assert.deepEqual(updates, [['dropdownWidth', 880]]);

(async () => {
    const settings = context.definitions;
    const registered = settings.getList();
    assert.ok(registered.includes(settings.relatedAlgorithm));
    assert.equal(settings.relatedAlgorithm.defaultValue, 'statistical');
    assert.deepEqual(Array.from(settings.relatedAlgorithm.options(), o => [o.value, o.text]),
        [['statistical', 'Статистический'], ['semantic', 'Семантический']]);
    assert.ok(registered.includes(settings.language));
    assert.deepEqual(Array.from(settings.language.options, option => option.value), ['en', 'ru']);
    assert.equal(settings.language.defaultValue(), 'ru');
    await settings.load();
    assert.equal(settings.translateFile.defaultValue, 'Ru_translated.csv');
    assert.equal(settings.language.name, 'Язык интерфейса');
    assert.equal(settings.dropdownWidth.category[1], 'Размер окна');
    assert.equal(settings.delimiter.options()[0].text, 'Запятая (,)');
    assert.equal(settings.translateFile.options()[0].text, 'Нет');

    values.set(settings.language.id, 'en');
    assert.equal(settings.language.name, 'Interface language');
    assert.equal(settings.dropdownWidth.category[1], 'Popup size');
    assert.equal(settings.delimiter.options()[0].text, 'Comma (,)');
    assert.equal(settings.translateFile.options()[0].text, 'None');
    assert.equal(settings.translateFile.options()[0].value, 'None');
    assert.equal(settings.translateFile.defaultValue, 'Ru_translated.csv');
    values.set(settings.language.id, 'ru');
    assert.equal(settings.language.name, 'Язык интерфейса');
    console.log('Popup layout and live language switching: passed');
})().catch(error => { console.error(error); process.exitCode = 1; });
