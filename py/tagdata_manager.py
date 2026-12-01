from . import paths
import csv
import time
import os
import sqlite3
from pathlib import Path
import folder_paths
from .wildcards import WildcardLoader

# ===============================================
# ユーティリティ
# ===============================================
def compact_tag(text):
    return "".join(str(text or "").casefold().replace("_", "").replace("-", "").split())


def escape_like(text):
    return text.replace("\\", "\\\\").replace("_", "\\_").replace("%", "\\%")


def load_category_map():
    category_map = {}
    category_map_path = paths.root_dir / "category_map.csv"

    with open(category_map_path, mode="r", encoding="utf-8") as file:
        reader = csv.DictReader(file)
        for row in reader:
            category = row.get("category")
            if not category:
                continue
            category_map[category] = {
                "categoryName": row.get("description"), 
                "site": row.get("site")
            }
    
    return category_map



# ===============================================
# タグデータを管理し、検索機能を提供する
# ===============================================
class TagDataManager:
    
    # -------------------------------------------
    # 静的プロパティ
    # -------------------------------------------
    enable: bool = True
    enable_embeddings: bool = False
    enable_loras: bool = False
    enable_wildcards: bool = False
    
    main_filename: str = None
    extra_filename: str = None
    translate_filename: str = None
    
    tables = ["main", "extra", "embeddings", "loras", "wildcards"]
    category_map = load_category_map()
    max_count: int = 50
    restrictAlias: bool = False
    
    conn = None

    @classmethod
    def related_alias_groups(cls, tag):
        if cls.conn is None:
            return ()
        entries = cls.conn.execute(
            "SELECT site,value FROM main_tags WHERE term=? AND site IN ('danbooru','e621')", (tag,),
        ).fetchall()
        danbooru = {value for site, value in entries if site == "danbooru" and value != tag}
        e621 = {value for site, value in entries if site == "e621"}
        if tag in e621:
            e621 = {tag}
        if len(e621) != 1:
            return danbooru, set(), set()
        canonical = next(iter(e621))
        variants = set()
        bridge = set()
        canonical_targets = set()
        for variant, target in cls.conn.execute("""
            SELECT e.term,d.value
            FROM main_tags e
            LEFT JOIN main_tags d ON d.term=e.term AND d.site='danbooru'
            WHERE e.value=? AND e.site='e621'
        """, (canonical,)):
            variants.add(variant)
            if target:
                bridge.add(target)
                if variant == canonical:
                    canonical_targets.add(target)
        # Follow an e621 alias through its canonical name only when all
        # Danbooru mappings from the group agree with that name's mapping.
        if canonical == tag or len(bridge) != 1 or bridge != canonical_targets:
            bridge.clear()
        return danbooru, variants, bridge
    
    
    # -------------------------------------------
    # 初期化
    # -------------------------------------------
    @classmethod
    def init_db(cls): 
        cls.conn = sqlite3.Connection(':memory:')
        
        # 各テーブル作成
        for table in cls.tables:
            cls.conn.execute(
                f'''
                CREATE TABLE IF NOT EXISTS {table}_tags (
                    term TEXT, 
                    text TEXT, 
                    value TEXT, 
                    category TEXT, 
                    postCount TEXT, 
                    categoryName TEXT, 
                    site TEXT, 
                    translate TEXT, 
                    wildcardValue TEXT,
                    compactTerm TEXT,
                    compactTranslate TEXT
                )
                '''
            )
            
            # 各テーブルにインデックスを作成
            cls.conn.execute(f'CREATE INDEX IF NOT EXISTS idx_{table}_term ON {table}_tags(term)')
            cls.conn.execute(f'CREATE INDEX IF NOT EXISTS idx_{table}_category ON {table}_tags(category)')
            cls.conn.execute(f'CREATE INDEX IF NOT EXISTS idx_{table}_categoryName_lower ON {table}_tags(LOWER(categoryName))')
        
        cls.conn.commit()

    
    @staticmethod
    def resolve_data_path(base_dir, filename):
        if filename == "None":
            return None
        if not isinstance(filename, str) or not filename:
            raise ValueError("filename must be a non-empty string")

        relative_path = Path(filename)
        if relative_path.is_absolute() or ".." in relative_path.parts:
            raise ValueError("filename must be relative to the data directory")

        base_path = os.path.realpath(base_dir)
        resolved_path = os.path.realpath(os.path.join(base_path, filename))
        if os.path.commonpath((base_path, resolved_path)) != base_path:
            raise ValueError("filename resolves outside the data directory")
        return resolved_path

    # -------------------------------------------
    # Main CSV
    # -------------------------------------------
    signatures = {}
    diagnostics = {}
    base_translations = {}
    translations = {}

    @classmethod
    def load_dictionary(cls, kind, filename):
        base = paths.translate_dir if kind == "translate" else paths.tags_dir
        start = time.monotonic()
        try:
            path = cls.resolve_data_path(base, filename)
            if path:
                if Path(path).suffix.lower() != ".csv":
                    raise ValueError("Expected a CSV dictionary")
                stat = os.stat(path)
                signature = (path, stat.st_mtime_ns, stat.st_size)
            else:
                signature = (None,)
            if cls.enable and cls.conn and cls.signatures.get(kind) == signature:
                cls.diagnostics[kind]["error"] = ""
                return
            rows = []
            if path and cls.enable:
                with open(path, encoding="utf-8-sig", newline="") as stream:
                    rows = [row for row in csv.reader(stream, strict=True) if row]
                columns = 2 if kind == "translate" else 4
                if not any(len(row) >= columns and row[0] for row in rows):
                    raise ValueError("No valid dictionary rows")
            if not cls.conn:
                cls.init_db()
            with cls.conn:
                if kind == "translate":
                    labels = {row[0]: row[-1] for row in rows if len(row) >= 2 and row[0]}
                    base_labels = labels.copy()
                    if path and cls.enable:
                        from .personal import overrides
                        labels.update(overrides(filename))
                    for table in cls.tables:
                        cls.conn.execute(f"UPDATE {table}_tags SET translate=NULL, compactTranslate=NULL")
                    cls.apply_translate(labels.items())
                else:
                    entries = cls.parse_csv(rows)
                    for entry in entries:
                        entry["translate"] = cls.translations.get(entry["value"])
                    cls.conn.execute(f"DELETE FROM {kind}_tags")
                    cls.insert_data_to_table(entries, kind, commit=False)
            if kind == "translate":
                cls.base_translations = base_labels
                cls.translations = labels
            setattr(cls, kind + "_filename", filename)
            cls.signatures[kind] = signature
            cls.diagnostics[kind] = dict(filename=filename, count=len(labels if kind == "translate" else entries),
                                         seconds=round(time.monotonic()-start, 3), error="")
        except (OSError, ValueError, csv.Error, sqlite3.Error) as error:
            cls.diagnostics.setdefault(kind, {})["error"] = f"{filename}: {error}"
            raise

    @classmethod
    def load_main(cls):
        cls.load_dictionary("main", cls.main_filename or "None")

    @classmethod
    def load_extra(cls):
        cls.load_dictionary("extra", cls.extra_filename or "None")

    @classmethod
    def load_translate(cls):
        cls.load_dictionary("translate", cls.translate_filename or "None")

    @classmethod
    def apply_translate(cls, rows: list[list[str]]):
        for row in rows:
            if len(row) < 2:
                continue
            
            tag = row[0]
            translate_str = row[-1]
            
            if not tag or not translate_str:
                continue
            
            for table in cls.tables:   
                cls.conn.execute(f'''
                    UPDATE {table}_tags 
                    SET translate = ?, compactTranslate = ?
                    WHERE term = ?
                ''', (translate_str, compact_tag(translate_str), tag))
        
        cls.sync_alias_translations()

    @classmethod
    def sync_alias_translations(cls):
        """Display each alias with its canonical tag's current translation.

        Match site and category so identical spellings from different sources
        cannot borrow unrelated meanings. NULL/empty canonical labels also clear
        stale alias labels after a dictionary switch or an intentional deletion.
        """
        if cls.conn is None:
            return
        for table in cls.tables:
            # Materialize the mapping once. A correlated self-UPDATE can make
            # SQLite revisit canonical rows for every alias on a full catalog.
            canonical = {
                (value, site, category): (translation, compact)
                for value, site, category, translation, compact in cls.conn.execute(
                    f"SELECT value,site,category,translate,compactTranslate "
                    f"FROM {table}_tags WHERE term=value AND (postCount IS NULL OR postCount!='Alias')")
            }
            changes = []
            for rowid, value, site, category, translation, compact in cls.conn.execute(
                    f"SELECT rowid,value,site,category,translate,compactTranslate "
                    f"FROM {table}_tags WHERE postCount='Alias'"):
                key = (value, site, category)
                if key in canonical and canonical[key] != (translation, compact):
                    changes.append((*canonical[key], rowid))
            cls.conn.executemany(
                f"UPDATE {table}_tags SET translate=?,compactTranslate=? WHERE rowid=?", changes)

    @classmethod
    def clear_translate_data(cls):
        if cls.conn is None:
            return
        
        # translateカラムを全てNULLにリセット
        for table in cls.tables:
            cls.conn.execute(f'UPDATE {table}_tags SET translate = NULL, compactTranslate = NULL')
        cls.conn.commit()
    
    
    # -------------------------------------------
    # Embeddings
    # -------------------------------------------
    @classmethod
    def load_embeddings(cls):
        if not cls.conn:
            cls.init_db()
        
        cls.clear_data_by_table("embeddings")

        if not cls.enable: return
        if not cls.enable_embeddings: return
        
        files = folder_paths.get_filename_list("embeddings")
        data = cls.parse_embeddings(files)

        cls.insert_data_to_table(data, "embeddings")
    
    
    # -------------------------------------------
    # LoRA
    # -------------------------------------------
    @classmethod
    def load_loras(cls):
        if not cls.conn:
            cls.init_db()
        
        cls.clear_data_by_table("loras")

        if not cls.enable: return
        if not cls.enable_loras: return
        
        files = folder_paths.get_filename_list("loras")
        data = cls.parse_loras(files)

        cls.insert_data_to_table(data, "loras")
    
    
    # -------------------------------------------
    # Wildcards
    # -------------------------------------------
    @classmethod
    def load_wildcards(cls, refresh_loader=True):
        if not cls.conn:
            cls.init_db()
        
        cls.clear_data_by_table("wildcards")
        if not cls.enable or not cls.enable_wildcards:
            return
        if refresh_loader:
            WildcardLoader.refresh()
        
        WildcardLoader.load()
        data = cls.parse_wildcards()

        cls.insert_data_to_table(data, "wildcards")
    

    # -------------------------------------------
    # データベースにデータを挿入
    # -------------------------------------------
    @classmethod
    def insert_data_to_table(cls, data, table, commit=True):
        for item in data:
            if item and item.get("term"):
                cls.conn.execute(
                    f'''
                    INSERT INTO {table}_tags (term, text, value, category, postCount, categoryName, site, translate, wildcardValue, compactTerm, compactTranslate)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ''', (
                        item.get("term"), 
                        item.get("text"), 
                        item.get("value"), 
                        item.get("category"), 
                        item.get("postCount"), 
                        item.get("categoryName"), 
                        item.get("site"), 
                        item.get("translate"), 
                        item.get("wildcardValue"),
                        compact_tag(item.get("term")),
                        compact_tag(item.get("translate")),
                    )
                )
        
        if commit:
            cls.conn.commit()
    
    
    # -------------------------------------------
    # パース
    # -------------------------------------------
    
    # --- CSV ---
    @classmethod
    def parse_csv(cls, rows: list[list[str]]):
        data = []

        for row in rows:
            if len(row) < 4:
                continue
            
            tag = row[0]
            category = row[1]
            postCount = row[2]
            aliasesStr = row[3]
            
            if not tag:
                continue # 空行や不正行をスキップ
            
            # --- メインデータ ---
            main_entry = {
                "term": tag, 
                "text": tag, 
                "value": tag, 
                "category": category if category else None, 
                "postCount": postCount if postCount else None, 
            }
            data.append(main_entry)

            # --- エイリアスデータ ---
            if aliasesStr:
                for aliasTag in aliasesStr.split(","):
                    if aliasTag:
                        alias_entry = {
                            "term": aliasTag, 
                            "text": f"{aliasTag} => {tag}", 
                            "value": tag, 
                            "category": category if category else None, 
                            "postCount": "Alias", 
                        }
                        data.append(alias_entry)
        
        # --- categoryName と site のマッピング ---
        for tagData in data:
            mapInfo = cls.category_map.get(tagData.get("category")) or {
                "categoryName": None, 
                "site": None
            }
            tagData["categoryName"] = mapInfo["categoryName"]
            tagData["site"] = mapInfo["site"]
        
        return data
    
    # --- Embeddings ---
    @classmethod
    def parse_embeddings(cls, files: list[str]):
        data = []
        for file in files:
            name = os.path.splitext(file)[0]
            data.append({
                "term": f"embedding:{name}", 
                "text": f"embedding:{name}", 
                "value": f"embedding:{name}", 
                "category": None, 
                "postCount": None, 
                "categoryName": "Embedding", 
                "site": None, 
            })
        
        return data
    
    # --- Loras ---
    @classmethod
    def parse_loras(cls, files: list[str]):
        data = []
        for file in files:
            name = os.path.splitext(file)[0]
            data.append({
                "term": f"lora:{name}", 
                "text": f"lora:{name}", 
                "value": f"<lora:{name}:1>", 
                "category": None, 
                "postCount": None, 
                "categoryName": "LoRA", 
                "site": None, 
            })
        
        return data
    
    # --- Wildcards ---
    @classmethod
    def parse_wildcards(cls):
        data = []
        wildcards = WildcardLoader.get_wildcards_dict()
        for key, value in wildcards.items():
            key = f"__{key}__"
            data.append({
                "term": key, 
                "text": key, 
                "value": key, 
                "category": None, 
                "postCount": None, 
                "categoryName": "Wildcard", 
                "site": None, 
                "wildcardValue": "\n".join(value)  # Usa \n come separatore invece di virgole
            })
        
        return data
    
    
    # -------------------------------------------
    # 検索
    # -------------------------------------------
    @classmethod
    def search(cls, term: str, category: list[str] = None):
        if not cls.enable or cls.conn is None: return []

        # For wildcards: strip __ delimiters so a search like __shot finds
        # __pmp/prmpt/imgcmp/shots__ by matching the leaf name.
        search_term = term
        is_wildcard_search = search_term.startswith('__')
        if search_term.startswith('__'):
            search_term = search_term[2:]
        if search_term.endswith('__') and len(search_term) > 2:
            search_term = search_term[:-2]

        escaped_term = escape_like(search_term)
        compact = compact_tag(search_term) or None
        escaped_compact = escape_like(compact) if compact is not None else None
        matching = "(term LIKE '%' || ? || '%' ESCAPE '\\' OR translate LIKE '%' || ? || '%' ESCAPE '\\' OR compactTerm LIKE '%' || ? || '%' ESCAPE '\\' OR compactTranslate LIKE '%' || ? || '%' ESCAPE '\\')"
        matching_params = [escaped_term, escaped_term, escaped_compact, escaped_compact]

        # Restrict Alias
        if cls.restrictAlias:
            where_clause = "(postCount IS NULL OR postCount != 'Alias' OR (postCount = 'Alias' AND (term = ? OR translate = ? OR compactTerm = ? OR compactTranslate = ?))) AND " + matching
            params = [search_term, search_term, compact, compact, *matching_params]
        else:
            where_clause = matching
            params = matching_params
        
        # カテゴリフィルタ
        if category and len(category) > 0:
            category_lower = [c.lower() for c in category]
            placeholders = ','.join(['?' for _ in category_lower])
            where_clause += f" AND LOWER(categoryName) IN ({placeholders})"
            params.extend(category_lower)
        
        # 各テーブルからのSELECT文を作成
        union_queries = []
        for table in cls.tables:
            union_queries.append(f'''
                SELECT term, text, value, category, postCount, categoryName, site, translate, wildcardValue, compactTerm
                FROM {table}_tags 
                WHERE {where_clause}
            ''')
        
        # UNIONで結合
        union_query = ' UNION ALL '.join(union_queries)
        
        # サブクエリとしてラップしてORDER BY
        # For wildcard searches, prioritize matches on the leaf name (after last /)
        if is_wildcard_search:
            query = f'''
            SELECT * FROM ({union_query})
            ORDER BY
                CASE
                    WHEN categoryName = 'Wildcard' AND term LIKE '%/' || ? || '%' ESCAPE '\\' THEN 0
                    WHEN categoryName = 'Wildcard' THEN 1
                    ELSE 2
                END ASC,
                CASE
                    WHEN postCount GLOB '[0-9]*' THEN CAST(postCount AS INTEGER)
                    ELSE -1
                END DESC,
                term ASC
            '''
            order_params = [escaped_term]
        else:
            query = f'''
            SELECT * FROM ({union_query})
            ORDER BY
                CASE
                    WHEN term = ? COLLATE NOCASE AND postCount IS NOT 'Alias' THEN 0
                    WHEN compactTerm = ? THEN 1
                    ELSE 2
                END ASC,
                CASE
                    WHEN postCount GLOB '[0-9]*' THEN CAST(postCount AS INTEGER)
                    ELSE -1
                END DESC,
                CASE
                    WHEN postCount GLOB '[0-9]*' THEN ''
                    ELSE postCount
                END ASC,
                term ASC
            '''
            order_params = [search_term.replace(" ", "_"), compact]
        
        # 取得数制限
        if cls.max_count is not None and cls.max_count > 0:
            query += f" LIMIT ?"
            all_params = []
            for _ in cls.tables:
                all_params.extend(params)
            all_params.extend(order_params)
            all_params.append(cls.max_count)
        else:
            all_params = []
            for _ in cls.tables:
                all_params.extend(params)
            all_params.extend(order_params)
        
        cursor = cls.conn.execute(query, all_params)
        results = []
        
        for row in cursor.fetchall():
            results.append({
                "term": row[0],
                "text": row[1], 
                "value": row[2],
                "category": row[3],
                "postCount": row[4],
                "categoryName": row[5],
                "site": row[6], 
                "translate": row[7], 
                "wildcardValue": row[8], 
            })
    
        return results
    
    
    # -------------------------------------------
    # データベースクリア
    # -------------------------------------------
    @classmethod
    def clear_data_by_table(cls, table):
        if cls.conn:
            cls.conn.execute(f"DELETE FROM {table}_tags")
            cls.conn.commit()
    
    
    # -------------------------------------------
    # データベース閉じる
    # -------------------------------------------
    @classmethod
    def close(cls):
        if cls.conn:
            cls.conn.close()
            cls.conn = None
            cls.signatures.clear()
            cls.base_translations = {}
            cls.translations = {}
            cls.diagnostics.clear()
    
    
    # -------------------------------------------
    # 有効無効の切り替え
    # -------------------------------------------
    @classmethod
    def toggle_enable(cls, value):
        if value == cls.enable and cls.conn:
            return
        cls.signatures.clear()
        cls.enable = value

        if value:
            # trueの場合、全データ読み直し
            cls.load_main()
            cls.load_extra()
            cls.load_translate()
            cls.load_embeddings()
            cls.load_loras()
            cls.load_wildcards()
        else:
            # false場合、データベースを閉じてメモリ解放
            cls.close()
