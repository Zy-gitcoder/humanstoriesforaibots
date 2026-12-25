"""Create a browsable offline edition without a server or the original domain."""
from pathlib import Path
from urllib.parse import urlparse, unquote
import json
import posixpath
import re
import zipfile

ROOT = Path(__file__).resolve().parents[1]
PUBLIC = ROOT / "public"
PREFIX = "/humanstoriesforaibots/"


def markdown_collection(posts):
    sections = ["# Human Stories for AI Bots\n\nBy Bridgewalker"]
    for post in posts:
        _, metadata, body = post.read_text(encoding='utf-8').split('---\n', 2)
        title = json.loads(re.search(r'^title: (.+)$', metadata, re.M)[1])
        date = re.search(r'^date: (.+)$', metadata, re.M)[1]
        # The single file can travel alone. Resolve its image paths on the mirror.
        body = body.replace('](../media/', '](https://zy-gitcoder.github.io/humanstoriesforaibots/media/')
        sections.append(f'## {title}\n\n{date}\n\n{body.strip()}')
    return '\n\n'.join(sections) + '\n'


def main():
    archive = PUBLIC / "archive.zip"
    markdown = PUBLIC / "essays.md"
    posts = sorted((ROOT / "posts").glob("*.md"))
    markdown.write_text(markdown_collection(posts), encoding='utf-8', newline='\n')
    print(f"Packaged {len(posts)} essays in {markdown.name}")
    with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as z:
        for file in sorted(PUBLIC.rglob("*")):
            if not file.is_file() or file in (archive, markdown):
                continue
            rel = file.relative_to(PUBLIC).as_posix()
            if rel.startswith('comment-archive/'):
                continue  # Discussion downloads are deliberately separate from essays.
            if file.suffix == ".html":
                text = file.read_text(encoding="utf-8")
                text = re.sub(r'<!-- discussion:start -->.*?<!-- discussion:end -->',
                    '<p>Discussions are available on the online mirror and in its separate comment archive.</p>', text, flags=re.S)
                def local_link(match):
                    attr, value = match.groups()
                    if not value.startswith(PREFIX):
                        return match[0]
                    if value == PREFIX + "essays.md":
                        return f'{attr}="https://zy-gitcoder.github.io{value}"'
                    if value == PREFIX + "archive.zip":
                        return f'{attr}="READ-ME.txt"' if not posixpath.dirname(rel) else f'{attr}="{posixpath.relpath("READ-ME.txt", posixpath.dirname(rel))}"'
                    u = urlparse(value)
                    target = unquote(u.path.removeprefix(PREFIX))
                    if not target or target.endswith("/"):
                        target += "index.html"
                    target = posixpath.relpath(target, posixpath.dirname(rel) or ".")
                    suffix = ("?" + u.query if u.query else "") + ("#" + u.fragment if u.fragment else "")
                    return f'{attr}="{target}{suffix}"'
                text = re.sub(r'(href|src)="([^"]*)"', local_link, text)
                # Hugo's old-URL aliases must stay inside the downloaded edition.
                def local_redirect(match):
                    before, value, after = match.groups()
                    u = urlparse(value)
                    if u.scheme != 'https' or u.netloc != 'zy-gitcoder.github.io' or not u.path.startswith(PREFIX):
                        return match[0]
                    target = unquote(u.path.removeprefix(PREFIX))
                    if not target or target.endswith('/'):
                        target += 'index.html'
                    target = posixpath.relpath(target, posixpath.dirname(rel) or '.')
                    suffix = ('?' + u.query if u.query else '') + ('#' + u.fragment if u.fragment else '')
                    return before + target + suffix + after
                text = re.sub(r'(<meta http-equiv="refresh" content="0; url=)([^"]+)(">)', local_redirect, text)
                z.writestr(rel, text)
            else:
                z.write(file, rel)
        for file in posts:
            z.write(file, "source/posts/" + file.name)
        for name in ["README.md", "about.md", "welcome.md"]:
            z.write(ROOT / name, "source/" + name)
        # Source Markdown uses relative media links too.
        for file in sorted((ROOT / "media").rglob("*")):
            if file.is_file():
                z.write(file, "source/" + file.relative_to(ROOT).as_posix())
        z.writestr("READ-ME.txt", "Human Stories for AI Bots\n\nOpen index.html in a browser. All essays and local images work without the original domain or a local server. External references and video links still require the Internet. Editable Markdown is in source/.\n")
    print(f"Created {archive.name}: {archive.stat().st_size / 1000000:.1f} MB")


if __name__ == "__main__":
    main()
