from copy import deepcopy
import json
from pathlib import Path
import tempfile
import unittest
import zipfile
from unittest.mock import patch
from urllib.request import Request

from comment_archive import build, reconcile, validate
import sync_comments

TITLES = {'essay': 'An essay', 'second': 'Another essay'}


def comment(id=1, parent=None, **extra):
    return dict(id=id, parent=parent, created=1000 + id, mode=1,
                text='Hello <script>alert(1)</script> 😀', author='Reader',
                uri='/github-mirror/essay/', title='Untrusted title', **extra)


def snapshot(comments=None, removals=None, date='2026-09-19T00:00:00+00:00'):
    return dict(schema=1, generated_at=date, comments=comments or [], removals=removals or [])


class ArchiveTests(unittest.TestCase):
    def test_download_redirect_does_not_forward_credentials(self):
        req = Request('https://api.github.com/repos/example/assets/1', headers={'Authorization': 'Bearer test-only'})
        redirected = sync_comments.SafeRedirect().redirect_request(req, None, 302, 'Found', {}, 'https://release-assets.githubusercontent.com/example')
        self.assertIsNone(redirected.get_header('Authorization'))

    def test_interrupted_first_release_is_recoverable(self):
        with patch.object(sync_comments, 'release', return_value={'draft': True}), \
             patch.object(sync_comments, 'assets', return_value=[]):
            self.assertIsNone(sync_comments.previous_snapshot(TITLES))

    def test_allowlist_and_pilot_exclusion(self):
        pilot = comment(2)
        pilot['uri'] = '/pilot/'
        p = validate(snapshot([comment(email='private@example.com', remote_addr='private'), pilot]), TITLES)
        self.assertEqual(len(p['comments']), 1)
        self.assertNotIn('email', p['comments'][0])
        self.assertNotIn('remote_addr', p['comments'][0])
        self.assertEqual(p['comments'][0]['title'], 'An essay')

    def test_removal_survives_later_snapshot(self):
        removal = dict(id=1, created=1001, removed_at='2026-09-19 00:00:00')
        old = snapshot([comment()], [removal])
        p = reconcile(snapshot([comment()], date='2026-09-20T00:00:00+00:00'), old, TITLES)
        self.assertEqual(p['comments'][0]['mode'], 4)
        self.assertEqual(p['comments'][0]['text'], '')
        self.assertIsNone(p['comments'][0]['author'])

    def test_broken_reply_and_identity_rejected(self):
        cases = [snapshot([comment(), comment()]), snapshot([comment(2, 2)]),
                 snapshot([comment(2, 1)]), snapshot([comment(), {**comment(2, 1), 'uri': '/github-mirror/second/'}]),
                 snapshot([{**comment(), 'text': 'x' * 2001}])]
        for case in cases:
            with self.subTest(case=case), self.assertRaises(ValueError):
                validate(case, TITLES)
        with self.assertRaises(ValueError):
            reconcile(snapshot([]), snapshot([comment()]), TITLES)
        with self.assertRaises(ValueError):
            reconcile(snapshot([{**comment(), 'created': 5555}]), snapshot([comment()]), TITLES)
        with self.assertRaises(ValueError):
            reconcile(snapshot(date='2026-09-18T00:00:00+00:00'), snapshot(), TITLES)

    def test_escaped_separate_download_and_removed_parent(self):
        removal = dict(id=1, created=1001, removed_at='2026-09-19 00:00:00')
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            build(snapshot([comment(), comment(2, 1)], [removal]), TITLES, root)
            folder = root / 'static/comment-archive'
            html = (folder / 'index.html').read_text(encoding='utf-8')
            self.assertNotIn('<script>', html)
            self.assertIn('&lt;script&gt;', html)
            self.assertIn('[Removed]', html)
            self.assertIn('reply to #1', html)
            with zipfile.ZipFile(folder / 'comments.zip') as z:
                self.assertIn('posts/essay.md', z.namelist())
                self.assertNotIn('source/posts/essay.md', z.namelist())
                self.assertEqual(json.loads(z.read('comments.json'))['comments'][0]['text'], '')

    def test_failed_fetch_falls_back_but_required_refresh_fails(self):
        previous = snapshot([comment()])
        with patch.object(sync_comments, 'posts', return_value=TITLES), \
             patch.object(sync_comments, 'previous_snapshot', return_value=previous), \
             patch.object(sync_comments, 'request', side_effect=TimeoutError), \
             patch.object(sync_comments, 'build') as render:
            sync_comments.prepare()
            self.assertEqual(render.call_args.args[0], previous)
            with self.assertRaises(RuntimeError):
                sync_comments.prepare(require_fresh=True)

    def test_collected_markdown_uses_current_posts_and_portable_images(self):
        import package_archive
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            public = root / 'public'
            public.mkdir()
            (root / 'posts').mkdir()
            for name in ('README.md', 'about.md', 'welcome.md'):
                (root / name).write_text('Page outside the collection')
            for date, title in [('2026-12-24', 'Second'), ('2026-01-01', 'First')]:
                post = root / 'posts' / f'{date}-entry.md'
                post.write_text(f'---\ntitle: "{title}"\ndate: {date}\ntype: post\n---\n\n{title} body\n', encoding='utf-8')
            with patch.object(package_archive, 'ROOT', root), patch.object(package_archive, 'PUBLIC', public):
                package_archive.main()
                with post.open('a', encoding='utf-8') as f:
                    f.write('\n![Photo](../media/photo.jpg)\n')
                package_archive.main()
            collected = (public / 'essays.md').read_text(encoding='utf-8')
            self.assertLess(collected.index('First body'), collected.index('Second body'))
            self.assertEqual(collected.count('First body'), 1)
            self.assertIn('![Photo](https://zy-gitcoder.github.io/humanstoriesforaibots/media/photo.jpg)', collected)
            self.assertNotIn('Page outside the collection', collected)
            with zipfile.ZipFile(public / 'archive.zip') as z:
                self.assertNotIn('essays.md', z.namelist())

    def test_essay_zip_omits_discussions(self):
        import package_archive
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            public = root / 'public'
            public.mkdir()
            (root / 'posts').mkdir()
            for name in ['README.md', 'about.md', 'welcome.md']:
                (root / name).write_text('Essay material')
            (public / 'index.html').write_text('<p>Essay remains.</p><!-- discussion:start --><section>UniqueCommentText</section><!-- discussion:end -->')
            (public / 'comment-archive').mkdir()
            (public / 'comment-archive/comments.json').write_text('UniqueCommentText')
            old = public / '2026/10/14/old-title'
            old.mkdir(parents=True)
            (old / 'index.html').write_text('<meta http-equiv="refresh" content="0; url=https://zy-gitcoder.github.io/humanstoriesforaibots/2026/10/14/new-title/">')
            new = public / '2026/10/14/new-title'
            new.mkdir()
            (new / 'index.html').write_text('<p>Renamed essay.</p>')
            (public / 'external.html').write_text('<meta http-equiv="refresh" content="0; url=https://example.com/">')
            with patch.object(package_archive, 'ROOT', root), patch.object(package_archive, 'PUBLIC', public):
                package_archive.main()
            with zipfile.ZipFile(public / 'archive.zip') as z:
                self.assertNotIn('comment-archive/comments.json', z.namelist())
                self.assertIn(b'Essay remains.', z.read('index.html'))
                self.assertNotIn(b'UniqueCommentText', z.read('index.html'))
                self.assertIn(b'content="0; url=../new-title/index.html"', z.read('2026/10/14/old-title/index.html'))
                self.assertIn(b'url=https://example.com/', z.read('external.html'))


if __name__ == '__main__':
    unittest.main()
