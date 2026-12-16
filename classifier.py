"""Shared rule-based classification: 分野 collections under ROOT and one 種類 tag. Explicit keyword rules only:
no AI, no network. Used by organize-library.py (backfill report/--apply) and by import paths for auto-detection."""
import re

ROOT = '分野から探す'      # the only browse root; 種類 is a tag, not a collection
KIND_TAGS = ('図版', 'データシート', '講義', 'マニュアル', '発表資料', '学位論文')  # an ordinary paper gets none
OTHER = 'その他'          # 分野 bucket for items that nothing places in a field
LEGACY_OTHER = '要確認'   # former name of that bucket; file_plan empties it, organize-library --apply removes it
# These are explicit keyword rules, not AI classifications. Multiple fields can match.
FIELDS = [
    ('計算機・アーキテクチャ/CGRA', r'cgra|coarse.grained|plasticine|morphosys|hycube|versat|spatial.comput'),
    ('計算機・アーキテクチャ/CPU・GPU', r'(^|[/ _])cpu([/ _]|$)|risc.v|processor|gpu|hwacha|vliw|out.of.order|matrix.extension|straight.(architecture|アーキテクチャ)'),
    ('計算機・アーキテクチャ/FPGA', r'fpga|field.programmable'),
    ('計算機・アーキテクチャ/アクセラレータ', r'accelerat|acceralator|dpu|neural|deep.learning|tensor|systolic'),
    ('計算機・アーキテクチャ/メモリ・インターコネクト', r'memory|sram|dram|interconnect|network.on.chip|networks?.on.chips?|on.chip.network|\bnoc\b|オンチップネットワーク|ネットワークオンチップ|ip\s*間接続|routing|hbm|(?<!kv.)cache|prefetch|load.store|\baxi\b|amba'),
    ('計算機・アーキテクチャ/並列処理・システム', r'parallel.(comput|process|program|pat)|parallelism|work.stealing|runtime|wafer.scale|datacenter|asic.cloud|environmental.footprint|celerity'),
    ('計算機・アーキテクチャ/基礎・講義', r'comparch|computer.architecture|cray'),
    ('数値演算/浮動小数点', r'floating.point|flopoco|(^|[/ _])fp([/ _]|$)|fp_arch|\bfpus?\b|浮動小数点'),
    ('数値演算/混合精度・可変精度', r'mixed.precision|transprecision|multi.precision|multiple.precision|variable.precision|bfloat|\bposits?\b|datatype|bit.serial'),
    ('コンパイラ・設計ツール/マッピング・スケジューリング', r'modulo|scheduling|mapping|dataflow|software.pipelining'),
    ('コンパイラ・設計ツール/ツールチェーン・設計手法', r'toolchain|compiler|chisel|verilog|hdl|design.flow|digital.flow|agile.(soc|hardware|chip|development|design)|design.space.exploration|architecture.exploration|cadadoc|cdadoc|xmml'),
    ('コンパイラ・設計ツール/高位合成', r'high.level.synthesis|(^|\W)hls(\W|$)|hls4ml|leflow'),
    ('コンパイラ・設計ツール/配置配線・物理設計', r'chip.placement|macro.placement|placement.and.rout|place.and.route|placer|floorplan|layout|\bdrc|pdk|レイアウト'),
    ('コンパイラ・設計ツール/検証・性能評価', r'verif|simulator|gem5|performance.estimation'),
    ('アナログ・電源回路/基準電圧・電流', r'bandgap|(^|[/ _])bgr([/ _]|$)|voltage.reference|current.reference|reference_bgr'),
    ('アナログ・電源回路/LDO・レギュレータ', r'(^|[/ _])ldo([/ _]|$)|low.dropout|regulator|pmu_ldo'),
    ('アナログ・電源回路/DC-DC・電源管理', r'buck|boost.converter|dc.dc|power.management|charge.pump'),
    ('アナログ・電源回路/整流器・エナジーハーベスティング', r'rectifier|rectification|energy.harvest|power.harvest|pmu_rectifier'),
    ('アナログ・電源回路/増幅器・アナログ基礎', r'(^|[/ _])amp([/ _]|$)|amplifier|/analog/|analog.circuit|analog.cmos'),
    ('アナログ・電源回路/起動・保護・クロック', r'/por/|power.on.reset|clamp|limiter|pmu_por|(^|[/ _])clk([/ _]|$)|clock|clkregen|(^|\W)esd'),
    ('無線給電・通信/コイル・アンテナ・給電', r'coil|antenna|wireless.power|inductive|magnetic|/radio_wave/|resonant|wpdt|power.transfer'),
    ('無線給電・通信/変復調・通信プロトコル', r'ask_detector|demod|modulat|load_mod|loadmod|/mac/|mac_protocol|/protocol/|csma|multiple.access|multi.access|ofdm|channel.coding|fading|wireless.communication'),
    ('無線給電・通信/RFID・NFC', r'rfid|nfc|wisp|rf430|ngc1081|lpc8n04|fm1208'),
    ('システム/電池不要SoC・センサネットワーク', r'battery.free|batteryless|wirelessly.powered|sensor.network|connected.matter|system_overview|bio.implant|microimplant|free.floating.implant|neurograin|mm.scale|mm.size|粒子状計算機'),
    ('システム/柔軟・形状自在システム', r'flexible.(substrate|electronic|sensor|hybrid|system|display|circuit)|on.flexible|stretchab|deformable|shape.(config|chang|shift|adapt)|形状自在|clothing|connected.matter'),
    ('機械学習/LLM・Transformer', r'\bllms?\b|large.language|transformer|kv.cache'),
    ('機械学習/モデル圧縮・量子化', r'quantiz|pruning|prunetrain|compress|distill|low.rank'),
    ('機械学習/学習・推論システム', r'federated|decentralized|non.iid|mlperf|tinyml|inference|edge.devices'),
    # Only ML itself: "for machine learning" / CNN hardware already lands in アクセラレータ.
    ('機械学習/応用・アルゴリズム', r'machine.learning.in.science|reinforcement.learning|\bvision\b|segmentation|reconstruction|recognition|object.detect|scene|geoml|\beeg|gesture|source.channel'),
    ('セキュリティ・信頼性/セキュリティ', r'trojan|adversarial|backdoor|badnets|secure|security|attack|authentication|privacy|vulnerab'),
    ('セキュリティ・信頼性/信頼性・劣化', r'reliab|\baging|\bageing|fault.toleran|soft.error'),
    ('新原理コンピューティング/メモリスタ・インメモリ計算', r'memrist|in.memory.comput|compute.in.memory|processing.in.memory'),
    ('新原理コンピューティング/振動子・イジング計算', r'\bising\b|coupled.oscillat|oscillatory|unconventional.comput'),
    ('新原理コンピューティング/量子計算', r'quantum|量子'),
    ('物理・デバイス/半導体デバイス・材料', r'ferroelectric|charge.trapping|memristive.materials'),
    ('物理・デバイス/物理・数学', r'gravitational|insertable.b.layer|cumulant'),
]
# Weaker signals, used only when no FIELDS rule matched: first the venue, then the project folder. First match wins.
FALLBACKS = [
    ('計算機・アーキテクチャ/並列処理・システム', r'architectural.support|computer.architecture|microarchitecture'),
    ('計算機・アーキテクチャ/FPGA', r'field.programmable'),
    ('コンパイラ・設計ツール/ツールチェーン・設計手法', r'design.automation'),
    ('計算機・アーキテクチャ/基礎・講義', r'processor/general'),
    ('無線給電・通信/コイル・アンテナ・給電', r'wireless_power/reader'),
    ('システム/電池不要SoC・センサネットワーク', r'sensor_projects'),
]


def classify(item, paths, has_field=False):
    """Return (分野 branches, 種類 tag or None). Uses title + original folder/file paths; filenames help for figure PDFs.
    has_field: the item already has a 分野 (rule or manual), so the weak FALLBACKS and その他 are not needed."""
    title = item['title'] or ''
    original = ' / '.join(paths).lower()
    text = title.lower() + ' / ' + original
    # PROCESSOR is a broad storage root, not proof that every paper is a CPU paper.
    text = text.replace('processor/', '')
    fields = {tuple(name.split('/')) for name, pattern in FIELDS if re.search(pattern, text)}
    if not fields and not has_field:
        weak = (item.get('venue') or '').lower() + ' / ' + original
        fields = {next((tuple(name.split('/')) for name, pattern in FALLBACKS if re.search(pattern, weak)), (OTHER,))}
    # 種類 only on positive evidence; no tag means an ordinary paper (or unknown).
    if re.search(r'/figures/', original): kind = '図版'
    elif re.search(r'datasheet|data.sheet|_ds_|rf430|ngc1081|lpc8n04|fm1208', text) or '/商用/' in original: kind = 'データシート'
    elif re.search(r'/general/|eth ca|ece579|asic_design_flow|/hdl/|lecture|comparch', text): kind = '講義'
    elif re.search(r'/doc/|/toolchains/|user.guide|releaseinfo|xmmlug|manual', text): kind = 'マニュアル'
    elif re.search(r'/presentation/|/chukan/|/build/|/build_sotsuron/|presentation/main.pdf', original): kind = '発表資料'
    elif re.search(r'/卒論/|thesis|dissertation|卒業論文|修士論文', text): kind = '学位論文'
    else: kind = None
    return sorted(fields), kind


def ensure(lib, parts):
    """Return the id of the nested collection `parts`, creating missing levels."""
    parent = None
    for name in parts:
        row = lib.db.execute('select id from collections where name=? and parent_id is ?', (name, parent)).fetchone()
        parent = row[0] if row else lib.db.execute('insert into collections(name,parent_id) values(?,?)', (name, parent)).lastrowid
    return parent


def file_plan(lib, item_id, fields, kind=None):
    """Insert one item's 分野 memberships and 種類 tag (caller holds the transaction). Additive, except that
    分野/その他 keeps only items with no other 分野 (rule or manual), legacy 要確認 is always left,
    and an item that already has a 種類 tag keeps it (one per item)."""
    for branch in fields:
        if branch != (OTHER,):
            lib.db.execute('insert or ignore into collection_items values(?,?)', (ensure(lib, (ROOT, *branch)), item_id))
    if kind and not lib.db.execute(f'select 1 from tags where item_id=? and tag in ({",".join("?" * len(KIND_TAGS))})', (item_id, *KIND_TAGS)).fetchone():
        lib.db.execute('insert or ignore into tags values(?,?)', (item_id, kind))
    field_root = ensure(lib, (ROOT,))
    buckets = [r[0] for r in lib.db.execute('select id from collections where parent_id=? and name in (?,?)', (field_root, OTHER, LEGACY_OTHER))]
    marks = ','.join('?' * len(buckets))
    in_field = lib.db.execute(f'''with recursive d(id) as (select id from collections where parent_id=?
        union select c.id from collections c join d on c.parent_id=d.id)
        select 1 from collection_items where item_id=? and collection_id in (select id from d) and collection_id not in ({marks})''',
        (field_root, item_id, *buckets)).fetchone()
    lib.db.execute(f'delete from collection_items where item_id=? and collection_id in ({marks})', (item_id, *buckets))
    if not in_field: lib.db.execute('insert or ignore into collection_items values(?,?)', (ensure(lib, (ROOT, OTHER)), item_id))


def assign(lib, item, extra_paths=()):
    """Classify one item dict (needs id/title; type/doi/arxiv/venue optional): 分野 collections plus a 種類 tag.
    Additive (see file_plan): other tags and reading status are untouched. Returns the planned labels."""
    fields, kind = classify(item, list(extra_paths))
    with lib.lock, lib.db:
        file_plan(lib, item['id'], fields, kind)
        lib.db.commit()
    return [' / '.join((ROOT, *branch)) for branch in fields] + ([kind] if kind else [])
