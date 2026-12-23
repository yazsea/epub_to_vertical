import os
import re
import zipfile
import tempfile
import threading
import tkinter as tk
from tkinter import filedialog, messagebox
from pathlib import Path

VERTICAL_CSS_BASE = """
/* === Added for Vertical Writing === */
html, body {
  writing-mode: vertical-rl !important;
  -webkit-writing-mode: vertical-rl !important;
  -epub-writing-mode: vertical-rl !important;
  line-break: strict;
  word-break: normal;
  hanging-punctuation: allow-end;
}

.tcy {
  text-combine-upright: all;
  -webkit-text-combine: horizontal;
  -epub-text-combine: horizontal;
}

.upright {
  text-orientation: upright;
  -webkit-text-orientation: upright;
}

p.scene-break-space {
  margin: 0 !important;
  padding: 0 !important;
  text-indent: 0 !important;
  width: 1em;
  height: 1em;
}
"""

VERTICAL_CSS_TIGHT_PARAGRAPH = """
/* === Tighten Paragraph Spacing === */
p, div {
  margin-top: 0 !important;
  margin-bottom: 0 !important;
  padding-top: 0 !important;
  padding-bottom: 0 !important;
}
"""

VERTICAL_CSS_FIRST_INDENT = """
/* === Auto First-Line Indent === */
p {
  text-indent: 1em;
}
"""

def get_unique_output_path(input_path: Path, output_dir: Path | None = None) -> Path:
    """出力先フォルダを考慮し、同名の *_tate.epub がある場合は連番を付ける"""
    target_dir = output_dir if output_dir else input_path.parent
    base_name = f"{input_path.stem}_tate"
    candidate = target_dir / f"{base_name}{input_path.suffix}"
    counter = 1
    while candidate.exists():
        candidate = target_dir / f"{base_name}_{counter}{input_path.suffix}"
        counter += 1
    return candidate

def strip_ruby_tags(html_fragment: str) -> str:
    """<ruby>漢字<rt>かんじ</rt></ruby> からルビ（<rt>/<rp>/<rtc>）を削除し、親文字のみ残す"""
    def _clean_ruby(match):
        inner = match.group(1)
        inner = re.sub(r'<(?:rt|rtc|rp)\b[^>]*>.*?</(?:rt|rtc|rp)>', '', inner, flags=re.DOTALL | re.IGNORECASE)
        inner = re.sub(r'</?rb\b[^>]*>', '', inner, flags=re.IGNORECASE)
        return inner

    return re.sub(r'<ruby\b[^>]*>(.*?)</ruby>', _clean_ruby, html_fragment, flags=re.DOTALL | re.IGNORECASE)

def clean_unnecessary_linebreaks(
    body_inner: str,
    remove_empty_p: bool,
    remove_inner_br: bool,
    keep_scene_break: bool
) -> str:
    """二重<p>・裸テキスト・属性付き<br>・無駄な空段落を整理する"""
    SCENE_MARKER = "___SCENE_BREAK_BLANK_LINE___"

    # 1. <br class="..."></br> や <br /> を標準の <br/> に正規化
    body_inner = re.sub(r'<br\b[^>]*>(?:\s*</br\s*>)?', '<br/>', body_inner, flags=re.IGNORECASE)
    body_inner = re.sub(r'</br\s*>', '', body_inner, flags=re.IGNORECASE)

    # 2. 二重ネストした <p><p>...</p> を解消
    body_inner = re.sub(r'<p\b[^>]*>\s*(<p\b[^>]*>)', r'\1', body_inner, flags=re.IGNORECASE)

    # 3. <p>...</p> 内の <br/><br/> を正規の段落分割 </p><p> に変換
    def split_p_by_double_br(m):
        open_tag, inner, close_tag = m.groups()
        parts = re.split(r'(?:<br/>\s*){2,}', inner, flags=re.IGNORECASE)
        cleaned_parts = [p.strip() for p in parts if p.strip()]
        if not cleaned_parts:
            return ''
        return ''.join(f'{open_tag}{part}{close_tag}\n' for part in cleaned_parts)

    body_inner = re.sub(
        r'(<p\b[^>]*>)(.*?)(</p>)',
        split_p_by_double_br,
        body_inner,
        flags=re.DOTALL | re.IGNORECASE
    )

    # 4. </p> の外側に裸で置かれたテキスト行を <p>...</p> で包む
    def wrap_bare_text_between_blocks(m):
        prev_close, raw_chunk, next_open = m.groups()
        text_without_br = re.sub(r'<br/>\s*', '', raw_chunk).strip()
        if not text_without_br:
            return f"{prev_close}{raw_chunk}{next_open}"

        lines = [ln.strip() for ln in re.split(r'<br/>\s*', raw_chunk) if ln.strip()]
        wrapped = '\n'.join(f'<p>{ln}</p>' for ln in lines)
        return f"{prev_close}\n{wrapped}\n{next_open}"

    body_inner = re.sub(
        r'(</(?:p|div|h[1-6])>)(.*?)(<(?:p|div|h[1-6])\b)',
        wrap_bare_text_between_blocks,
        body_inner,
        flags=re.DOTALL | re.IGNORECASE
    )

    # 空段落の正規表現
    empty_block = (
        r'(?:<(?:p|div)\b[^>]*>'
        r'(?:\s|&nbsp;|&#160;|&#xA0;|\u00A0|\u3000|\u200B|\uFEFF|<br/>|<span\b[^>]*>(?:\s|&nbsp;|\u3000)*</span>)*'
        r'</(?:p|div)>\s*)'
    )

    if remove_empty_p and keep_scene_break:
        scene_symbol_p = (
            r'<(?:p|div)\b[^>]*>\s*'
            r'(?:[\s\u3000]*[*＊◇◆☆★○●◎※―－\-＝=・･]{1,}[\s\u3000]*)+'
            r'(?:<br/>\s*)*</(?:p|div)>\s*'
        )
        body_inner = re.sub(
            rf'(?:{empty_block}|(?:<br/>\s*))+({scene_symbol_p})',
            rf'\n{SCENE_MARKER}\n\1',
            body_inner,
            flags=re.IGNORECASE
        )
        body_inner = re.sub(
            rf'({scene_symbol_p})(?:{empty_block}|(?:<br/>\s*))+',
            rf'\1\n{SCENE_MARKER}\n',
            body_inner,
            flags=re.IGNORECASE
        )
        body_inner = re.sub(
            rf'{empty_block}{{3,}}',
            f'\n{SCENE_MARKER}\n',
            body_inner,
            flags=re.IGNORECASE
        )

    if remove_empty_p:
        body_inner = re.sub(empty_block, '', body_inner, flags=re.IGNORECASE)
        body_inner = re.sub(r'(<(?:p|div)\b[^>]*>)\s*(?:<br/>\s*)+', r'\1', body_inner, flags=re.IGNORECASE)
        body_inner = re.sub(r'(?:<br/>\s*)+(</(?:p|div)>)', r'\1', body_inner, flags=re.IGNORECASE)
        body_inner = re.sub(r'(</(?:p|div|h[1-6])>)\s*(?:<br/>\s*)+', r'\1\n', body_inner, flags=re.IGNORECASE)
        body_inner = re.sub(r'(?:<br/>\s*)+(<(?:p|div|h[1-6])\b)', r'\n\1', body_inner, flags=re.IGNORECASE)

    if remove_inner_br:
        body_inner = re.sub(
            r'(?<![。．！？!?」』）］】〉》〕＞\n])\s*<br/>\s*',
            '',
            body_inner,
            flags=re.IGNORECASE
        )

    if remove_empty_p and keep_scene_break:
        body_inner = re.sub(rf'(?:{re.escape(SCENE_MARKER)}\s*)+', f'{SCENE_MARKER}\n', body_inner)
        body_inner = body_inner.replace(SCENE_MARKER, '<p class="scene-break-space">&#160;</p>')

    body_inner = re.sub(r'\n\s*\n+', '\n', body_inner)
    return body_inner

def normalize_first_line_indent(body_inner: str, auto_indent: bool) -> str:
    """冒頭1字下げON時、元の全角スペース字下げが二重になるのを防ぎ、始め括弧等は調整する"""
    if not auto_indent:
        return body_inner

    def fix_p_indent(match):
        open_tag, inner, close_tag = match.groups()
        if 'scene-break-space' in open_tag:
            return match.group(0)
        cleaned_inner = re.sub(r'^[\s\u3000]+', '', inner)
        if re.match(r'^(?:<[^>]+>)*[「『（【〈《〔]', cleaned_inner):
            if 'style=' in open_tag.lower():
                open_tag = re.sub(
                    r'style=(["\'])(.*?)\1',
                    r'style=\1\2; text-indent: 0;\1',
                    open_tag,
                    count=1,
                    flags=re.IGNORECASE
                )
            else:
                open_tag = open_tag[:-1] + ' style="text-indent: 0;">'
        return f"{open_tag}{cleaned_inner}{close_tag}"

    return re.sub(r'(<p\b[^>]*>)(.*?)(</p>)', fix_p_indent, body_inner, flags=re.DOTALL | re.IGNORECASE)

def convert_p_to_br_tags(body_inner: str, auto_indent: bool) -> str:
    """<p>...</p> を剥がし、末尾に <br/> を付けた形式に変換する"""
    def _replace_p(match):
        open_tag, inner, _ = match.groups()
        # 場面転換用の空段落だった場合は1行の <br/> に変換
        if 'scene-break-space' in open_tag:
            return '<br/>\n'

        cleaned = inner.strip()
        if not cleaned or cleaned in ('&#160;', '&nbsp;', '\u00A0', '\u3000'):
            return '<br/>\n'

        # 冒頭1字下げがONの場合は、テキスト先頭に全角スペースを1つ補う（始め括弧は除外）
        if auto_indent:
            cleaned = re.sub(r'^[\s\u3000]+', '', cleaned)
            if not re.match(r'^(?:<[^>]+>)*[「『（【〈《〔]', cleaned):
                cleaned = '　' + cleaned

        return f'{cleaned}<br/>\n'

    return re.sub(r'(<p\b[^>]*>)(.*?)(</p>)', _replace_p, body_inner, flags=re.DOTALL | re.IGNORECASE)

def convert_text_for_vertical(text: str) -> str:
    """本文テキストを縦書き向けに整形する"""
    text = re.sub(r'[-－]{2,}', '――', text)
    text = text.replace('・・・', '…')
    text = re.sub(r'([!?！？])([!?！？])', lambda m: (
        '<span class="tcy">'
        + m.group(0).replace('！', '!').replace('？', '?')
        + '</span>'
    ), text)
    text = re.sub(r'(?<![0-9A-Za-z_])([0-9]{2})(?![0-9A-Za-z_])', r'<span class="tcy">\1</span>', text)
    return text

def process_xhtml_content(
    html_str: str,
    remove_empty_p: bool = True,
    remove_inner_br: bool = False,
    keep_scene_break: bool = True,
    auto_indent: bool = True,
    convert_p_to_br: bool = False,
    remove_ruby: bool = False
) -> str:
    """<body>内のルビ削除・不要改行削除・段落→<br>変換・テキストノード変換を行う"""
    body_match = re.search(r'(<body\b[^>]*>)(.*?)(</body>)', html_str, flags=re.DOTALL | re.IGNORECASE)
    if not body_match:
        return html_str

    head_part = html_str[:body_match.start()]
    body_open, body_inner, body_close = body_match.groups()
    tail_part = html_str[body_match.end():]

    if remove_ruby:
        body_inner = strip_ruby_tags(body_inner)

    body_inner = clean_unnecessary_linebreaks(
        body_inner,
        remove_empty_p=remove_empty_p,
        remove_inner_br=remove_inner_br,
        keep_scene_break=keep_scene_break
    )

    if convert_p_to_br:
        body_inner = convert_p_to_br_tags(body_inner, auto_indent=auto_indent)
    else:
        body_inner = normalize_first_line_indent(body_inner, auto_indent=auto_indent)

    tokens = re.split(r'(<[^>]+>)', body_inner)
    in_script_or_style = False
    converted_tokens = []

    for token in tokens:
        if token.startswith('<'):
            lower_tok = token.lower()
            if lower_tok.startswith('<script') or lower_tok.startswith('<style'):
                in_script_or_style = True
            elif lower_tok.startswith('</script') or lower_tok.startswith('</style'):
                in_script_or_style = False
            converted_tokens.append(token)
        else:
            if not in_script_or_style and token.strip():
                converted_tokens.append(convert_text_for_vertical(token))
            else:
                converted_tokens.append(token)

    return head_part + body_open + ''.join(converted_tokens) + body_close + tail_part

def update_opf(opf_path: Path):
    """OPFの<spine>に page-progression-direction="rtl" を設定する"""
    content = opf_path.read_text(encoding='utf-8')
    if re.search(r'<spine\b[^>]*page-progression-direction=', content):
        content = re.sub(
            r'(<spine\b[^>]*page-progression-direction=)(["\']).*?\2',
            r'\1"rtl"',
            content
        )
    else:
        content = re.sub(
            r'<spine\b',
            r'<spine page-progression-direction="rtl"',
            content,
            count=1
        )
    opf_path.write_text(content, encoding='utf-8')

def build_vertical_css(tight_paragraph: bool, auto_indent: bool) -> str:
    css = VERTICAL_CSS_BASE
    if tight_paragraph:
        css += VERTICAL_CSS_TIGHT_PARAGRAPH
    if auto_indent:
        css += VERTICAL_CSS_FIRST_INDENT
    return css

def update_css(css_path: Path, tight_paragraph: bool, auto_indent: bool):
    """CSSの横書き指定を無効化し、縦書きCSSを追記する"""
    content = css_path.read_text(encoding='utf-8')
    content = re.sub(
        r'((?:-webkit-|-epub-)?writing-mode\s*:\s*horizontal-tb\s*;?)',
        r'/* \1 */',
        content,
        flags=re.IGNORECASE
    )
    content += "\n" + build_vertical_css(tight_paragraph, auto_indent)
    css_path.write_text(content, encoding='utf-8')

def repack_epub(source_dir: Path, output_epub: Path):
    """EPUB仕様に従い mimetype を無圧縮先頭でZIP圧縮する"""
    with zipfile.ZipFile(output_epub, 'w') as zf:
        mimetype_file = source_dir / 'mimetype'
        if mimetype_file.exists():
            zf.write(mimetype_file, 'mimetype', compress_type=zipfile.ZIP_STORED)

        for root, _, files in os.walk(source_dir):
            for file in sorted(files):
                full_path = Path(root) / file
                rel_path = full_path.relative_to(source_dir).as_posix()
                if rel_path == 'mimetype':
                    continue
                zf.write(full_path, rel_path, compress_type=zipfile.ZIP_DEFLATED)

def convert_epub_to_vertical(
    input_path: Path,
    output_dir: Path | None = None,
    remove_empty_p: bool = True,
    remove_inner_br: bool = False,
    tight_paragraph: bool = True,
    keep_scene_break: bool = True,
    auto_indent: bool = True,
    convert_p_to_br: bool = False,
    remove_ruby: bool = False
) -> Path:
    """1ファイルを変換し、重複しない出力パスを返す"""
    output_path = get_unique_output_path(input_path, output_dir)

    with tempfile.TemporaryDirectory() as tmpdir:
        tmp_path = Path(tmpdir)
        with zipfile.ZipFile(input_path, 'r') as zf:
            zf.extractall(tmp_path)

        css_files = list(tmp_path.rglob('*.css'))
        opf_files = list(tmp_path.rglob('*.opf'))
        html_files = (
            list(tmp_path.rglob('*.xhtml'))
            + list(tmp_path.rglob('*.html'))
            + list(tmp_path.rglob('*.htm'))
        )

        for opf in opf_files:
            update_opf(opf)

        if css_files:
            for css in css_files:
                update_css(css, tight_paragraph, auto_indent)
        else:
            default_css = tmp_path / 'vertical_override.css'
            default_css.write_text(build_vertical_css(tight_paragraph, auto_indent), encoding='utf-8')

        for html_file in html_files:
            raw_html = html_file.read_text(encoding='utf-8')
            new_html = process_xhtml_content(
                raw_html,
                remove_empty_p=remove_empty_p,
                remove_inner_br=remove_inner_br,
                keep_scene_break=keep_scene_break,
                auto_indent=auto_indent,
                convert_p_to_br=convert_p_to_br,
                remove_ruby=remove_ruby
            )
            if not css_files and '</head>' in new_html.lower():
                rel_css = os.path.relpath(tmp_path / 'vertical_override.css', html_file.parent).replace('\\', '/')
                new_html = re.sub(
                    r'(</head>)',
                    f'<link rel="stylesheet" type="text/css" href="{rel_css}"/>\n\\1',
                    new_html,
                    count=1,
                    flags=re.IGNORECASE
                )
            html_file.write_text(new_html, encoding='utf-8')

        repack_epub(tmp_path, output_path)
    return output_path


class EpubVerticalGUI:
    def __init__(self, root: tk.Tk):
        self.root = root
        self.root.title("EPUB 縦書き変換ツール")
        self.root.geometry("660x730")
        self.root.resizable(False, False)

        self.selected_files: list[Path] = []
        self.output_dir: Path | None = None

        frame = tk.Frame(root, padx=16, pady=14)
        frame.pack(fill=tk.BOTH, expand=True)

        desc = tk.Label(
            frame,
            text="EPUBファイル（複数選択可）またはフォルダを追加し、「OK」を押すと変換を開始します。\nファイル名は「元のファイル名_tate.epub」（重複時は連番）で出力されます。",
            justify=tk.LEFT
        )
        desc.pack(anchor="w", pady=(0, 8))

        # 1. ファイル・フォルダ選択＆個別削除エリア
        file_frame = tk.LabelFrame(frame, text="1. 変換対象ファイル", padx=10, pady=8)
        file_frame.pack(fill=tk.X, pady=(0, 8))

        btn_row = tk.Frame(file_frame)
        btn_row.pack(fill=tk.X, pady=(0, 6))

        self.select_file_btn = tk.Button(
            btn_row,
            text="ファイルを追加（複数選択可）...",
            command=self.select_files
        )
        self.select_file_btn.pack(side=tk.LEFT, padx=(0, 6))

        self.select_dir_btn = tk.Button(
            btn_row,
            text="フォルダを追加...",
            command=self.select_folder
        )
        self.select_dir_btn.pack(side=tk.LEFT, padx=(0, 6))

        self.remove_item_btn = tk.Button(
            btn_row,
            text="選択項目を削除",
            command=self.remove_selected_items
        )
        self.remove_item_btn.pack(side=tk.RIGHT)

        list_container = tk.Frame(file_frame)
        list_container.pack(fill=tk.X)

        scrollbar = tk.Scrollbar(list_container, orient=tk.VERTICAL)
        self.file_listbox = tk.Listbox(
            list_container,
            height=5,
            bg="#ffffff",
            selectmode=tk.EXTENDED,
            yscrollcommand=scrollbar.set
        )
        scrollbar.config(command=self.file_listbox.yview)
        self.file_listbox.pack(side=tk.LEFT, fill=tk.X, expand=True)
        scrollbar.pack(side=tk.RIGHT, fill=tk.Y)

        self.file_listbox.bind("<Delete>", lambda e: self.remove_selected_items())
        self.file_listbox.bind("<BackSpace>", lambda e: self.remove_selected_items())

        # 2. 出力先フォルダ指定エリア
        out_frame = tk.LabelFrame(frame, text="2. 出力先フォルダ", padx=10, pady=8)
        out_frame.pack(fill=tk.X, pady=(0, 8))

        out_row = tk.Frame(out_frame)
        out_row.pack(fill=tk.X)

        self.var_out_dir = tk.StringVar(value="（未指定：元のファイルと同じフォルダに出力）")
        self.out_entry = tk.Entry(out_row, textvariable=self.var_out_dir, state="readonly", readonlybackground="#f7fafc")
        self.out_entry.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 6))

        self.out_browse_btn = tk.Button(out_row, text="フォルダ指定...", command=self.select_output_dir)
        self.out_browse_btn.pack(side=tk.LEFT, padx=(0, 4))

        self.out_reset_btn = tk.Button(out_row, text="リセット", command=self.reset_output_dir)
        self.out_reset_btn.pack(side=tk.LEFT)

        # 3. 改行削除・余白・字下げ・ルビオプション
        opt_frame = tk.LabelFrame(frame, text="3. 改行・段落余白・字下げ・ルビオプション", padx=10, pady=8)
        opt_frame.pack(fill=tk.X, pady=(0, 10))

        self.var_remove_empty_p = tk.BooleanVar(value=True)
        self.chk_empty_p = tk.Checkbutton(
            opt_frame,
            text="無駄な改行・空段落（二重<p>・裸テキスト整形・不要<br>等）を削除する（推奨）",
            variable=self.var_remove_empty_p,
            command=self._update_option_states
        )
        self.chk_empty_p.pack(anchor="w")

        self.var_keep_scene_break = tk.BooleanVar(value=True)
        self.chk_scene = tk.Checkbutton(
            opt_frame,
            text="　└ 場面転換の空行保持（3行以上の連続空行や「◇◆◇」「＊」等の記号前後を1行残す）",
            variable=self.var_keep_scene_break
        )
        self.chk_scene.pack(anchor="w")

        self.var_convert_p_to_br = tk.BooleanVar(value=False)
        chk_p2br = tk.Checkbutton(
            opt_frame,
            text="段落タグ（<p>〜</p>）を改行タグ（〜<br/>）に変換する",
            variable=self.var_convert_p_to_br
        )
        chk_p2br.pack(anchor="w")

        self.var_tight_paragraph = tk.BooleanVar(value=True)
        chk2 = tk.Checkbutton(
            opt_frame,
            text="段落間の広い空き（横書き用の上下margin）を詰めて通常の行間にする（推奨）",
            variable=self.var_tight_paragraph
        )
        chk2.pack(anchor="w")

        self.var_auto_indent = tk.BooleanVar(value=True)
        chk3 = tk.Checkbutton(
            opt_frame,
            text="段落冒頭を1字下げにする（会話文の「『（等は除外・二重字下げ防止）",
            variable=self.var_auto_indent
        )
        chk3.pack(anchor="w")

        self.var_remove_inner_br = tk.BooleanVar(value=False)
        chk4 = tk.Checkbutton(
            opt_frame,
            text="句読点・閉じ括弧以外の文途中の単一 <br/> もつなげる（手動折り返し除去）",
            variable=self.var_remove_inner_br
        )
        chk4.pack(anchor="w")

        self.var_remove_ruby = tk.BooleanVar(value=False)
        chk5 = tk.Checkbutton(
            opt_frame,
            text="ルビ（ふりがな）を削除する（親文字のみ残す）",
            variable=self.var_remove_ruby
        )
        chk5.pack(anchor="w")

        # 4. OK / キャンセルボタン
        action_frame = tk.Frame(frame)
        action_frame.pack(fill=tk.X, pady=(0, 10))

        self.ok_btn = tk.Button(
            action_frame,
            text="OK（変換開始）",
            command=self.start_conversion,
            width=18,
            height=2,
            bg="#2b6cb0",
            fg="white",
            font=("sans-serif", 10, "bold"),
            state=tk.DISABLED
        )
        self.ok_btn.pack(side=tk.LEFT, padx=(0, 8))

        self.cancel_btn = tk.Button(
            action_frame,
            text="キャンセル",
            command=self.cancel_action,
            width=14,
            height=2
        )
        self.cancel_btn.pack(side=tk.LEFT)

        # ログエリア
        log_label = tk.Label(frame, text="処理ログ:")
        log_label.pack(anchor="w")

        self.log_box = tk.Text(frame, height=8, state=tk.DISABLED, bg="#f7fafc")
        self.log_box.pack(fill=tk.BOTH, expand=True, pady=(4, 0))

    def _update_option_states(self):
        if self.var_remove_empty_p.get():
            self.chk_scene.config(state=tk.NORMAL)
        else:
            self.chk_scene.config(state=tk.DISABLED)

    def log(self, message: str):
        self.log_box.config(state=tk.NORMAL)
        self.log_box.insert(tk.END, message + "\n")
        self.log_box.see(tk.END)
        self.log_box.config(state=tk.DISABLED)

    def add_paths(self, paths: list[Path]):
        existing = {p.resolve() for p in self.selected_files}
        added_count = 0

        for p in paths:
            if not p.exists():
                continue
            if p.is_dir():
                for epub in sorted(p.rglob("*.epub")):
                    if re.search(r'_tate(_\d+)?$', epub.stem, re.IGNORECASE):
                        continue
                    resolved = epub.resolve()
                    if resolved not in existing:
                        self.selected_files.append(epub)
                        self.file_listbox.insert(tk.END, str(epub))
                        existing.add(resolved)
                        added_count += 1
            elif p.is_file() and p.suffix.lower() == ".epub":
                resolved = p.resolve()
                if resolved not in existing:
                    self.selected_files.append(p)
                    self.file_listbox.insert(tk.END, str(p))
                    existing.add(resolved)
                    added_count += 1

        if self.selected_files:
            self.ok_btn.config(state=tk.NORMAL)

        if added_count > 0:
            self.log(f"{added_count} 件のEPUBを追加しました（合計 {len(self.selected_files)} 件）。")
        else:
            self.log("追加できる新規のEPUBファイルが見つかりませんでした。")

    def remove_selected_items(self):
        selected_indices = list(self.file_listbox.curselection())
        if not selected_indices:
            return

        for idx in reversed(selected_indices):
            self.file_listbox.delete(idx)
            del self.selected_files[idx]

        self.log(f"{len(selected_indices)} 件のファイルをリストから削除しました（残り {len(self.selected_files)} 件）。")
        if not self.selected_files:
            self.ok_btn.config(state=tk.DISABLED)

    def select_files(self):
        file_paths = filedialog.askopenfilenames(
            title="変換するEPUBファイルを選択（複数選択可）",
            filetypes=[("EPUBファイル", "*.epub"), ("すべてのファイル", "*.*")]
        )
        if file_paths:
            self.add_paths([Path(fp) for fp in file_paths])

    def select_folder(self):
        folder_path = filedialog.askdirectory(title="EPUBが入ったフォルダを選択")
        if folder_path:
            self.add_paths([Path(folder_path)])

    def select_output_dir(self):
        folder_path = filedialog.askdirectory(title="変換後のEPUBの保存先フォルダを選択")
        if folder_path:
            self.output_dir = Path(folder_path)
            self.var_out_dir.set(str(self.output_dir))
            self.log(f"出力先フォルダを設定しました: {self.output_dir}")

    def reset_output_dir(self):
        self.output_dir = None
        self.var_out_dir.set("（未指定：元のファイルと同じフォルダに出力）")
        self.log("出力先フォルダをデフォルト（元ファイルと同じ場所）に戻しました。")

    def cancel_action(self):
        if self.selected_files:
            self.selected_files = []
            self.file_listbox.delete(0, tk.END)
            self.ok_btn.config(state=tk.DISABLED)
            self.log("リストをすべてクリアしました。")
        else:
            self.root.destroy()

    def start_conversion(self):
        if not self.selected_files:
            messagebox.showwarning("未選択", "先にEPUBファイルまたはフォルダを追加してください。")
            return

        if self.output_dir and not self.output_dir.exists():
            messagebox.showerror("エラー", f"指定された出力先フォルダが存在しません:\n{self.output_dir}")
            return

        remove_empty_p = self.var_remove_empty_p.get()
        keep_scene_break = self.var_keep_scene_break.get()
        convert_p_to_br = self.var_convert_p_to_br.get()
        tight_paragraph = self.var_tight_paragraph.get()
        auto_indent = self.var_auto_indent.get()
        remove_inner_br = self.var_remove_inner_br.get()
        remove_ruby = self.var_remove_ruby.get()
        files_to_process = list(self.selected_files)
        target_out_dir = self.output_dir

        self._set_controls_state(tk.DISABLED)

        threading.Thread(
            target=self._run_conversion,
            args=(
                files_to_process,
                target_out_dir,
                remove_empty_p,
                remove_inner_br,
                tight_paragraph,
                keep_scene_break,
                auto_indent,
                convert_p_to_br,
                remove_ruby
            ),
            daemon=True
        ).start()

    def _set_controls_state(self, state):
        for btn in (
            self.select_file_btn,
            self.select_dir_btn,
            self.remove_item_btn,
            self.out_browse_btn,
            self.out_reset_btn,
            self.ok_btn,
            self.cancel_btn,
        ):
            btn.config(state=state)

    def _run_conversion(
        self,
        file_paths: list[Path],
        output_dir: Path | None,
        remove_empty_p: bool,
        remove_inner_br: bool,
        tight_paragraph: bool,
        keep_scene_break: bool,
        auto_indent: bool,
        convert_p_to_br: bool,
        remove_ruby: bool
    ):
        success_count = 0
        for in_path in file_paths:
            self.root.after(0, self.log, f"変換中: {in_path.name} ...")
            try:
                out_path = convert_epub_to_vertical(
                    in_path,
                    output_dir=output_dir,
                    remove_empty_p=remove_empty_p,
                    remove_inner_br=remove_inner_br,
                    tight_paragraph=tight_paragraph,
                    keep_scene_break=keep_scene_break,
                    auto_indent=auto_indent,
                    convert_p_to_br=convert_p_to_br,
                    remove_ruby=remove_ruby
                )
                success_count += 1
                self.root.after(0, self.log, f"  -> 完了: {out_path}")
            except Exception as e:
                self.root.after(0, self.log, f"  -> エラー ({in_path.name}): {e}")

        def finish():
            self._set_controls_state(tk.NORMAL)
            if not self.selected_files:
                self.ok_btn.config(state=tk.DISABLED)
            messagebox.showinfo("完了", f"{success_count} / {len(file_paths)} 件の変換が完了しました。")

        self.root.after(0, finish)


if __name__ == "__main__":
    root = tk.Tk()
    app = EpubVerticalGUI(root)
    root.mainloop()
