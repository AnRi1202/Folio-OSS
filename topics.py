"""本文からのテーマ語抽出（純粋関数のみ。DB・I/O・外部通信なし）。

英単語・カタカナ語・漢字語を頻度で集計し、タイトル/抄録に重みを付けて上位を返す。
日本語は形態素解析を使わず、漢字連なりとカタカナ語を語として扱う。
"""
import re, unicodedata

# 分野横断で頻出するがテーマを示さない語（小文字）。3文字未満は長さ条件で除外済み。
STOP_EN = {
    'the', 'and', 'for', 'with', 'this', 'that', 'from', 'have', 'has', 'had', 'was', 'were', 'are', 'its',
    'can', 'may', 'will', 'would', 'could', 'should', 'paper', 'papers', 'proposed', 'based', 'using', 'used',
    'use', 'also', 'more', 'most', 'than', 'then', 'when', 'which', 'while', 'about', 'into', 'over', 'under',
    'between', 'through', 'each', 'such', 'only', 'both', 'these', 'those', 'there', 'here', 'what', 'all',
    'any', 'per', 'via', 'etc', 'fig', 'figure', 'table', 'section', 'page', 'result', 'results', 'method',
    'methods', 'approach', 'system', 'systems', 'design', 'performance', 'new', 'high', 'low', 'large',
    'small', 'different', 'various', 'present', 'due', 'made', 'make', 'one', 'two', 'three', 'first',
    'second', 'third', 'shown', 'shows', 'see', 'figs', 'among', 'without', 'within', 'because', 'however',
    'therefore', 'additionally', 'further', 'well', 'way', 'ways', 'case', 'cases',
    'number', 'value', 'values', 'size', 'form', 'order', 'set', 'sets', 'given', 'let', 'vs', 'lot',
}
# 日本語の論文文中で頻出する汎用語（漢字語・カタカナ語）。
STOP_JA = {
    '論文', '手法', '提案', '開発', '設計', '評価', '実験', '結果', '考察', '結論', '序論', '本研究', '本稿',
    '本章', '場合', '程度', '比較', '従来', '提案手法', '既存', '課題', '問題', '要素', '技術', '研究',
    'システム', '使用', '採用', '実現', '確認', '検討', '提案する', '用い', '行う', '基盤',
}

WORD_EN = re.compile(r"[a-z][a-z0-9\-]{2,}")
KATAKANA = re.compile(r"[ァ-ヴー]{3,}")
KANJI = re.compile(r"[一-鿿]{2,8}")
BODY_CAP = 400_000  # 1アイテムの本文読込上限（文字）。超長PDFの頻度集計を有界にする


def tokenize(text):
    """本文テキストからテーマ語の候補列を返す（純粋関数）。"""
    # NFKC: PDF書誌由来の合字（ﬁ/ﬂ等）を分解して単語分断を防ぎ、全角英数も揃える
    text = unicodedata.normalize('NFKC', text or '')
    out = []
    for w in WORD_EN.findall(text.lower()):
        if w in STOP_EN: continue
        if '-' in w and sum(c.isalpha() for c in w) < 3: continue
        out.append(w)
    for k in KATAKANA.findall(text or ''):
        k = k.rstrip('ー')
        if len(k) >= 3 and k not in STOP_JA:
            out.append(k)
    for run in KANJI.findall(text or ''):
        if run not in STOP_JA:
            out.append(run)
    return out


def extract(texts, title='', abstract='', limit=15):
    """ページ本文列・タイトル・抄録から {テーマ語: 重み} の上位 limit 件を返す（純粋関数）。

    重み = 本文出現回数 + タイトル×6 + 抄録×3。同スコアは語の辞書順で安定。
    """
    counts = {}
    body = '\n'.join(texts)[:BODY_CAP]
    for term in tokenize(body):
        counts[term] = counts.get(term, 0) + 1
    for text, boost in ((title, 6), (abstract, 3)):
        for term in tokenize(text):
            counts[term] = counts.get(term, 0) + boost
    ranked = sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))[:limit]
    return dict(ranked)
