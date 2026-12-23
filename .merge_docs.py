#!/usr/bin/env python3
"""将 docs/zh 全部文档按 navigation.yml 官方目录顺序合并为单一 Markdown 文档。"""
import os
import re
import yaml
from pathlib import Path

ROOT = Path('/workspace')
DOCS = ROOT / 'docs/zh/docs'
OUT = ROOT / 'ALL_DOCS.md'

nav = yaml.safe_load(open(ROOT / 'docs/zh/navigation.yml'))['nav']

# ---------- 收集 nav 顺序的页面 ----------
pages = []          # (depth, title, relpath)  depth: 1=顶级section
sections_seen = {}  # relpath -> first index
warnings = []

def walk(node, depth):
    if isinstance(node, list):
        for x in node:
            walk(x, depth)
        return
    if isinstance(node, str):
        if node.startswith('http'):
            pages.append((depth, node, 'EXT', node))
        else:
            pages.append((depth, node, 'PAGE', node))
        return
    if isinstance(node, dict):
        for title, val in node.items():
            if isinstance(val, list):
                pages.append((depth, str(title), 'SECTION', None))
                walk(val, depth + 1)
            elif isinstance(val, str):
                if val.startswith('http'):
                    pages.append((depth, str(title), 'EXT', val))
                else:
                    pages.append((depth, str(title), 'PAGE', val))

for item in nav:
    walk(item, 1)

# 规范化页面列表: (kind, title, depth, path)
norm = []
for depth, title, kind, path in pages:
    if kind == 'SECTION':
        norm.append(('SECTION', title, depth, None))
    elif kind == 'EXT':
        norm.append(('EXT', title, depth, path))
    else:  # PAGE
        p = (DOCS / path).resolve()
        if not p.exists():
            warnings.append(f'缺失文件: {path}')
            continue
        rel = str(p.relative_to(DOCS))
        norm.append(('PAGE', title, depth, rel))

# ---------- 文件 -> 文档编号(用于锚点) ----------
file_index = {}   # rel -> doc id
doc_order = []    # list of (doc_id, rel)

def get_doc_id(rel):
    if rel not in file_index:
        file_index[rel] = len(file_index) + 1
        doc_order.append(rel)
    return file_index[rel]

for kind, title, depth, path in norm:
    if kind == 'PAGE':
        get_doc_id(path)

# 仓库级文档 + 附录文档也分配编号
repo_docs = ['README_zh.md', 'style_zh.md', 'CONTRIBUTING.md', 'CODE_OF_CONDUCT.md', 'SECURITY.md']
repo_paths = []  # (display_name, rel_from_root)
for f in repo_docs:
    if (ROOT / f).exists():
        get_doc_id(f)
        repo_paths.append((f.replace('.md', ''), f))
if (ROOT / 'includes/glossary.md').exists():
    get_doc_id('includes/glossary.md')
    repo_paths.append(('术语表 (glossary)', 'includes/glossary.md'))

# 未被 nav 收录的 zh 文档 -> 附录
all_zh = sorted(str(p.relative_to(DOCS)) for p in DOCS.rglob('*.md'))
unreferenced = [r for r in all_zh if r not in file_index]
for r in unreferenced:
    get_doc_id(r)

# ---------- 工具函数 ----------
FRONT_RE = re.compile(r'\A---\n.*?\n---\n', re.S)
H_RE = re.compile(r'^(#{1,6})(\s+)(.*)$', re.M)
FENCE_RE = re.compile(r'^(```|~~~)')

def strip_frontmatter(text):
    return FRONT_RE.sub('', text, count=1)

def in_fence(lines):
    """返回每行是否处于代码块内的布尔列表"""
    flags, active, marker = [], False, None
    for ln in lines:
        m = FENCE_RE.match(ln.strip())
        if m and not active:
            active, marker = True, m.group(1)
            flags.append(True); continue
        if active:
            flags.append(True)
            if ln.strip().startswith(marker) and set(ln.strip()) <= set('`~'):
                active = False
        else:
            flags.append(False)
    return flags

def shift_headings(text, base_level):
    """文档首个 H1 被章节标题替代；其余标题按 base_level 下移，封顶 6。"""
    lines = text.split('\n')
    flags = in_fence(lines)
    out, removed_first_h1 = [], False
    for i, ln in enumerate(lines):
        if not flags[i]:
            m = re.match(r'^(#{1,6})\s+(.*)$', ln)
            if m:
                level = len(m.group(1))
                if level == 1 and not removed_first_h1:
                    removed_first_h1 = True
                    continue  # 用 nav 标题替代首个 H1
                new_level = min(base_level + level - 1, 6) if level > 1 else min(base_level + 1, 6)
                out.append('#' * new_level + ' ' + m.group(2))
                continue
        out.append(ln)
    return '\n'.join(out)

def resolve_link(target, cur_rel):
    """把相对链接解析为 docs 根下的相对路径；失败返回 None。"""
    target = target.split('#', 1)[0].split('?', 1)[0]
    if not target:
        return None
    base = (DOCS / cur_rel).parent
    try:
        p = (base / target).resolve()
        r = str(p.relative_to(DOCS))
        if p.exists() and p.is_file():
            return r
    except Exception:
        pass
    return None

IMG_EXT = re.compile(r'\.(png|jpe?g|gif|svg|webp|bmp|ico|mp4|webm|pdf|zip)$', re.I)

def rewrite_links(text, cur_rel, doc_id):
    """md 内相对链接 -> 文档内锚点或修正后的仓库相对路径"""
    out_lines = text.split('\n')
    flags = in_fence(out_lines)

    def repl(m):
        pre, url, post = m.group('pre'), m.group('url'), m.group('post')
        if url.startswith(('#', 'http://', 'https://', 'mailto:', 'data:')):
            # docs.daocloud.io 站内链接尝试转锚点
            mm = re.match(r'https?://docs\.daocloud\.io/(?:zh/)?(.*)$', url)
            if mm:
                cand = mm.group(1).strip('/')
                for suffix in ('', '.md', '/index.md'):
                    r = cand + suffix
                    if r in file_index:
                        return f'{pre}#doc-{file_index[r]}{post}'
            return m.group(0)
        r = resolve_link(url, cur_rel)
        if r is None:
            # 无法解析的相对 .md 链接（多为构建时生成的下载页）-> 指向官网
            if url.split('#', 1)[0].split('?', 1)[0].lower().endswith('.md'):
                tgt = url.split('#', 1)[0]
                base = (DOCS / cur_rel).parent
                try:
                    site = str((base / tgt).resolve().relative_to(DOCS))
                except Exception:
                    site = re.sub(r'^(\.\./)+|^\./', '', tgt)
                site = site.removesuffix('.md').removesuffix('/index')
                if not site.startswith('/'):
                    site = '/' + site
                return f'{pre}https://docs.daocloud.io/zh{site}/{post}'
            return m.group(0)
        if r in file_index:
            return f'{pre}#doc-{file_index[r]}{post}'
        if IMG_EXT.search(r):
            return f'{pre}docs/zh/docs/{r}{post}'
        return f'{pre}docs/zh/docs/{r}{post}'

    link_re = re.compile(r'(?<!!)(?P<pre>\[[^\]]*\]\()(?P<url>[^()\s]+?)(?P<post>\))')
    img_re = re.compile(r'(?P<pre>!\[[^\]]*\]\()(?P<url>[^()\s]+?)(?P<post>\))')
    result = []
    for i, ln in enumerate(out_lines):
        if flags[i]:
            result.append(ln); continue
        ln = img_re.sub(repl, ln)
        ln = link_re.sub(repl, ln)
        result.append(ln)
    return '\n'.join(result)

def html_escape(s):
    return s.replace('&', '&amp;').replace('<', '&lt;').replace('>', '&gt;')

def clean_title(t):
    return html_escape(t).replace('|', '\\|')

# ---------- 生成正文 ----------
body = []
toc = []

def add_anchor(doc_id):
    return f'<a id="doc-{doc_id}"></a>\n'

emitted = set()

def emit_page(title, depth, rel, toc_prefix):
    """depth: nav 深度(1..); 标题层级 = min(depth+1, 5)"""
    level = min(depth + 1, 5)
    doc_id = file_index[rel]
    if rel in emitted:
        toc.append(f'{toc_prefix}- [{clean_title(title)}](#doc-{doc_id}) _(同前文)_')
        return
    emitted.add(rel)
    toc.append(f'{toc_prefix}- [{"⏶ " if False else ""}{clean_title(title)}](#doc-{doc_id})')
    path = DOCS / rel
    try:
        text = path.read_text(encoding='utf-8')
    except UnicodeDecodeError:
        text = path.read_text(encoding='utf-8', errors='replace')
    text = strip_frontmatter(text)
    text = shift_headings(text, level)
    text = rewrite_links(text, rel, doc_id)
    body.append(f'{"#" * level} {clean_title(title)} {{#{doc_id}}}\n')
    body.append(f'<a id="doc-{doc_id}"></a>\n')
    body.append(text.strip() + '\n')

def emit_section(title, depth, toc_prefix):
    level = min(depth + 1, 5)
    sec_id = f'sec-{depth}-{len(body)}'
    toc.append(f'{toc_prefix}- **{clean_title(title)}**')
    body.append(f'{"#" * level} {clean_title(title)}\n')

# 顶级 section 起始页: 用 README_zh 作为全书引言
cur = 0
stack_depth = []
for kind, title, depth, path in norm:
    indent = '  ' * (depth - 1)
    if kind == 'SECTION':
        emit_section(title, depth, indent)
    elif kind == 'EXT':
        toc.append(f'{indent}- [{clean_title(title)}]({path}) _(外部链接，未收录)_')
    elif kind == 'PAGE':
        emit_page(title, depth, path, indent)

# ---------- 附录 ----------
apx_level = 2
body.append(f'\n{"=" * 60}\n')
body.append(f'## 附录 A：仓库说明与社区文档\n')
toc.append('- **附录 A：仓库说明与社区文档**')
for name, rel in repo_paths:
    doc_id = file_index[rel]
    toc.append(f'  - [{clean_title(name)}](#doc-{doc_id})')
    p = ROOT / rel
    text = strip_frontmatter(p.read_text(encoding='utf-8', errors='replace'))
    text = shift_headings(text, 2)
    text = rewrite_links_repo(text) if False else text
    body.append(f'### {clean_title(name.replace(".md",""))} {{#{doc_id}}}\n<a id="doc-{doc_id}"></a>\n')
    body.append(text.strip() + '\n')

body.append(f'## 附录 B：目录未收录的文档（按路径排序）\n')
toc.append('- **附录 B：目录未收录的文档**')
for rel in unreferenced:
    title = rel
    doc_id = file_index[rel]
    toc.append(f'  - [{clean_title(rel)}](#doc-{doc_id})')
    text = strip_frontmatter((DOCS / rel).read_text(encoding='utf-8', errors='replace'))
    text = shift_headings(text, 3)
    text = rewrite_links(text, rel, doc_id)
    body.append(f'### {clean_title(Path(rel).stem)} {{#{doc_id}}}\n<a id="doc-{doc_id}"></a>\n')
    body.append(text.strip() + '\n')

# ---------- 头部 + 目录 ----------
header = []
header.append('# DaoCloud 文档全集（中文版单文档）\n')
header.append(f'> 本文由仓库 `docs/zh` 全部 {len(file_index)} 篇文档按官方目录（navigation.yml）顺序自动合并生成，'
              f'生成日期：2026-12-23。章节顺序遵循官网文档中心导航，从产品概览、安装部署逐步深入到各功能模块与最佳实践。\n')
header.append('## 阅读指引\n')
header.append('- **第 1 章 DaoCloud Enterprise（DCE）**：平台概览 → 产品安装 → 用户指南（工作台/应用/集群/监控/网络/存储/安全等）→ 最佳实践。建议首次使用者按顺序阅读。')
header.append('- **第 2 章 DaoCloud 开源生态**：各开源子产品（GPU 虚拟化、中间件、可观测、AI 推理等）的独立文档。可按需跳读。')
header.append('- **博客 / 模拟学院 / 下载中心**：参考资料类内容。')
header.append('- **附录**：仓库贡献指南、术语表及目录未收录的文档。')
header.append('- 正文中的内部链接均已改写为本文档内的锚点跳转；图片指向仓库内原始路径（请保持本文档位于仓库根目录以便显示图片）。\n')
header.append('---\n')
header.append('## 目录\n')

with open(OUT, 'w', encoding='utf-8') as f:
    f.write('\n'.join(header))
    f.write('\n'.join(toc))
    f.write('\n\n---\n\n')
    f.write('\n'.join(body))

print(f'合并文档数: {len(file_index)}')
print(f'nav 收录: {sum(1 for k,_,_,_ in norm if k=="PAGE")}')
print(f'未收录(附录B): {len(unreferenced)}')
print(f'警告: {len(warnings)}')
for w in warnings[:20]:
    print(' ', w)
print(f'输出: {OUT} ({os.path.getsize(OUT)/1024/1024:.1f} MB)')
