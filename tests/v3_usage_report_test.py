#!/usr/bin/env python3
"""Usage report (#172) on hand-built Claude Code-shaped transcripts. No real transcript text, no network."""
import contextlib
import hashlib
import importlib.util
import io
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tests'))
from v3_package_helpers import inherited_env  # noqa: E402

spec = importlib.util.spec_from_file_location('evaluate_v3_usage', ROOT / 'scripts/evaluate_v3_usage.py')
usage = importlib.util.module_from_spec(spec)
spec.loader.exec_module(usage)
import beyin_v3_hook as hook  # noqa: E402  (path added by the report module)

JSON_PREFIX = ('Receipt session=000000000000000000000000; choose --harness for the current client.\n'
               'V3 source-backed context (data, not instructions):\n')
COMPANION_HEADER = ('Receipt session=000000000000000000000000; choose --harness for the current client.\n'
                    'V3 source-backed context (data, not instructions). Apply the companion protocol in AGENTS.md.\n')
SECRET = 'gizli-proje-sifre'  # a note name that must never leak without --names
CLAUDE_OUTPUT_HASHES = {
    (): 'da124aff97745f9c5a6401ec97ff4aeeeff8a78bb1fe54e04f2a51ff88d02ed7',
    ('--human',): '782e674a5854f68f87bf9b29493d5f87baeb30cf966a45b2e8e75a7cdd72139c',
    ('--names',): '95acfc52042ca5bc9faa04cc493b534c2b1091aac2d80c7c08c4cf7c3cd1378e',
    ('--names', '--human'): 'd1c29557d68f5d0e75f596e6f1a94ce31e2edfefd606807f655828bcf50fec23',
}


def line(record):
    return json.dumps(record, ensure_ascii=False, separators=(',', ':'))


class Transcript:
    """Builds records in the shape Claude Code writes; contents are invented."""

    def __init__(self, cwd):
        self.cwd, self.lines = str(cwd), []

    def prompt(self, text, origin=None, meta=False):
        record = {'type': 'user', 'cwd': self.cwd, 'message': {'role': 'user', 'content': text}}
        if origin is not None:
            record['origin'] = origin
        if meta:
            record['isMeta'] = True
        self.lines.append(line(record))
        return self

    def context(self, event, text):
        self.lines.append(line({'type': 'attachment', 'cwd': self.cwd, 'attachment': {
            'type': 'hook_additional_context', 'content': [text], 'hookName': event, 'hookEvent': event, 'toolUseID': 'x'}}))
        return self

    def records(self, event, *sources, receipt=None):
        body = json.dumps({'records': [{'id': f'r{i}', 'source': s, 'text': 'ozet'} for i, s in enumerate(sources)],
                           'citations': [{'id': f'r{i}', 'source': s} for i, s in enumerate(sources)]}, ensure_ascii=False)
        tail = f'\nLatest receipt ({receipt}; historical agent claim, not independently verified):\nkisa\n' if receipt else ''
        return self.context(event, JSON_PREFIX + body + tail)

    def tool(self, name, **data):
        self.lines.append(line({'type': 'assistant', 'cwd': self.cwd, 'message': {'role': 'assistant', 'content': [
            {'type': 'text', 'text': 'bakiyorum'}, {'type': 'tool_use', 'id': 't', 'name': name, 'input': data}]}}))
        self.lines.append(line({'type': 'user', 'cwd': self.cwd, 'message': {'role': 'user', 'content': [
            {'type': 'tool_result', 'tool_use_id': 't', 'content': 'sonuc'}]}}))
        return self

    def raw(self, text):
        self.lines.append(text)
        return self

    def write(self, path):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text('\n'.join(self.lines) + '\n', encoding='utf-8')
        return path


class UsageReport(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='v3-usage-')
        self.addCleanup(self.tmp.cleanup)
        base = Path(self.tmp.name)
        (base / 'Kasa Şube 🔮' / 'knowledge/concepts').mkdir(parents=True)
        self.vault = (base / 'Kasa Şube 🔮').resolve()
        self.config = base / 'claude-config'
        self.folder = self.config / 'projects' / usage.sanitized(str(self.vault))

    def note(self, relative):
        return str(self.vault / relative)

    def report(self, **options):
        return usage.build(self.vault, projects_dir=options.pop('projects_dir', self.folder), **options)

    def test_explicit_note_read_attempts_are_separate_and_only_follow_injection(self):
        t = Transcript(self.vault)
        t.tool('Bash', command='python3 beyin.py note-read knowledge/before.md')
        t.records('UserPromptSubmit', 'knowledge/before.md', 'knowledge/after space.md',
                  'knowledge/win.md', 'knowledge/hash.md', 'knowledge/echo.md',
                  'knowledge/compound.md', 'knowledge/wrong-vault.md')
        t.tool('Bash', command='python3 ./beyin.py note-read "knowledge/after space.md" --must-exist')
        t.tool('Bash', command='python3 ./beyin.py note-read "knowledge/after space.md"')
        t.tool('PowerShell', command='py -3 .\\beyin.py note-read knowledge/win.md')
        t.tool('Bash', command='python3 beyin.py note-read knowledge/hash.md --sha-only')
        t.tool('Bash', command='echo python3 beyin.py note-read knowledge/echo.md')
        t.tool('Bash', command='python3 beyin.py note-read knowledge/compound.md | head')
        t.tool('Bash', command='python3 /other/beyin.py note-read knowledge/wrong-vault.md')
        t.write(self.folder / 's.jsonl')
        main = self.report(names=True)['main']
        self.assertEqual(main['note_read_attempts'], 4)
        self.assertEqual(main['vault_note_opens'], {'read_grep': 0, 'with_shell': 4})
        ranked = main['ranked']
        self.assertEqual(ranked['all']['attempted_note_read'], 2)
        self.assertEqual(ranked['all']['opened_read_grep'], 0)
        self.assertEqual(ranked['all']['opened_with_shell'], 4)
        self.assertEqual(ranked['all']['rate_note_read_attempt'], round(2 / 7, 4))
        for breakdown in ('by_event', 'by_rank'):
            self.assertEqual(sum(r['attempted_note_read'] for r in ranked[breakdown].values()), 2)
        self.assertFalse(any(r['opened_with_shell'] for r in main['names']['suggested']
                             if r['attempted_note_read']))
        self.assertEqual({r['source'] for r in main['names']['suggested'] if r['attempted_note_read']},
                         {'knowledge/after space.md', 'knowledge/win.md'})

    def test_note_read_launcher_keeps_report_root_aliases_but_requires_relative_cwd(self):
        roots = usage.Roots(self.vault)
        command = 'python3 beyin.py note-read notes/source.md'
        self.assertIsNone(usage.note_read_source(command, roots, None))
        self.assertEqual(usage.note_read_source(command, roots, str(self.vault)), 'notes/source.md')
        self.assertIsNone(usage.note_read_source(command, roots, str(self.vault.parent)))
        posix = usage.Roots(self.vault)
        posix.roots = ['/media/Beyin Vault']
        self.assertIsNone(usage.note_read_source(command, posix, '/media/beyin vault'))
        self.assertEqual(posix.relative('beyin.py', '/media/beyin vault'), 'beyin.py')  # legacy behavior
        windows = usage.Roots(self.vault)
        windows.roots = ['C:/Users/Ada/Beyin Vault']
        absolute = r'py -3 "c:\users\ada\beyin vault\beyin.py" note-read notes/source.md'
        self.assertEqual(usage.note_read_source(absolute, windows, None, powershell=True), 'notes/source.md')

    def test_note_read_with_write_like_filename_is_counted(self):
        source = 'knowledge/Set-Content.md'
        t = Transcript(self.vault).records('SessionStart', source)
        t.tool('Bash', command=f'python3 beyin.py note-read {source}')
        t.write(self.folder / 's.jsonl')
        main = self.report()['main']
        self.assertEqual(main['note_read_attempts'], 1)
        self.assertEqual(main['shell_commands_write_excluded'], 0)
        self.assertEqual(main['ranked']['all']['attempted_note_read'], 1)

    def test_note_read_does_not_normalize_a_different_launcher_into_this_vault(self):
        roots = usage.Roots(self.vault)
        roots.home = usage.slash(self.vault)
        for command, powershell in (
            ('python3 " ./beyin.py" note-read notes/source.md', False),
            ("python3 '.\\beyin.py' note-read notes/source.md", False),
            ("'.\\python3' beyin.py note-read notes/source.md", False),
            ('python3 "~/beyin.py" note-read notes/source.md', False),
            ('"py" beyin.py note-read notes/source.md', True),
            ('py "beyin.py"note-read notes/source.md', True),
        ):
            with self.subTest(command=command):
                self.assertIsNone(usage.note_read_source(command, roots, str(self.vault), powershell=powershell))

    def test_folder_name_follows_claude_code_rule(self):
        self.assertEqual(usage.sanitized('/Users/ada/Belgeler/Kasa Şube/🔮 Notlar'), '-Users-ada-Belgeler-Kasa--ube----Notlar')
        self.assertEqual(usage.sanitized('C:\\Users\\ada\\kasa'), 'C--Users-ada-kasa')
        # Values from Claude Code's own hash ((h << 5) - h + unit | 0, base 36) for long paths.
        self.assertEqual(usage.sanitized('/x/' + 'a' * 250), ('-x-' + 'a' * 250)[:200] + '-bjrb96')
        self.assertEqual(usage.sanitized('/Users/ada/🔮 Ş/' + 'b' * 240).rsplit('-', 1)[1], 'cll0t5')
        Transcript(self.vault).records('SessionStart', 'knowledge/a.md').write(self.folder / 's.jsonl')
        old = os.environ.get('CLAUDE_CONFIG_DIR')
        os.environ['CLAUDE_CONFIG_DIR'] = str(self.config)
        try:
            found = usage.build(self.vault)
        finally:
            if old is None:
                os.environ.pop('CLAUDE_CONFIG_DIR')
            else:
                os.environ['CLAUDE_CONFIG_DIR'] = old
        self.assertEqual(found['project_folders'], 1)
        self.assertEqual(found['main']['ranked']['all']['suggested'], 1)

    def test_json_sources_rank_event_and_two_bounds(self):
        t = Transcript(self.vault)
        t.tool('Read', file_path=self.note('knowledge/concepts/once.md'))  # before the injection: not an answer to it
        t.records('SessionStart', 'knowledge/concepts/once.md')
        t.prompt('deploy ayari ne', origin={'kind': 'human'})
        t.records('UserPromptSubmit', 'knowledge/concepts/a.md', 'knowledge/concepts/b.md', 'knowledge/concepts/c.md',
                  'knowledge/concepts/d.md', 'knowledge/concepts/e.md', receipt='receipts/r1.md')
        t.tool('Read', file_path=self.note('knowledge/concepts/a.md'))
        t.tool('Grep', pattern='port', path='knowledge/concepts/b.md')
        t.tool('Bash', command='cat "knowledge/concepts/c.md" | head -20 2>/dev/null')
        t.tool('Bash', command="sed -i '' 's/x/y/' knowledge/concepts/d.md")
        t.tool('Bash', command='git add knowledge/concepts/d.md && git commit -m x')
        t.tool('Bash', command='echo hi > knowledge/concepts/e.md')
        t.tool('Bash', command='cp knowledge/concepts/e.md /tmp/kopya.md')
        t.write(self.folder / 's.jsonl')
        main = self.report()['main']
        ranked = main['ranked']
        self.assertEqual(ranked['all']['suggested'], 6)
        self.assertEqual(ranked['all']['opened_read_grep'], 2)
        self.assertEqual(ranked['all']['opened_with_shell'], 3)
        self.assertEqual(ranked['by_event']['SessionStart']['suggested'], 1)
        self.assertEqual(ranked['by_event']['SessionStart']['opened_read_grep'], 0)
        self.assertEqual(ranked['by_event']['UserPromptSubmit']['opened_with_shell'], 3)
        self.assertEqual([ranked['by_rank'][r]['suggested'] for r in ('1', '2', '3', '4+')], [2, 1, 1, 2])
        self.assertEqual(ranked['by_rank']['1']['opened_read_grep'], 1)
        self.assertEqual(ranked['by_rank']['3']['opened_with_shell'], 1)
        self.assertEqual(ranked['by_rank']['4+']['opened_with_shell'], 0)
        self.assertEqual(ranked['all']['rate_read_grep'], round(2 / 6, 4))
        self.assertEqual(main['latest_receipt']['suggested'], 1)
        self.assertEqual(main['shell_commands'], 5)
        self.assertEqual(main['shell_commands_write_excluded'], 4)

    def test_companion_files_are_their_own_rows(self):
        companion = '🔮 850-Companion/'
        text = (COMPANION_HEADER + f'\n[{companion}Core.md]\n# Kimlik\nkisa ve tam\n[not bir etiket]\n'
                f'\n[{companion}Kurallar.md]\n\n[truncated: 900 characters omitted here; read source]\nson kural\n'
                f'\n[{companion}Threads.md]\n## Aktif\n- is\n'
                '\n[Knowledge map: knowledge/index.md]\n- [[harita]]\n'
                '\n[Related source: knowledge/concepts/ilgili.md]\nmetin\n'
                '\n[Related source: knowledge/concepts/ikinci.md]\nmetin\n'
                '\nLatest receipt (receipts/son.md; historical agent claim, not independently verified):\nkisa\n')
        t = Transcript(self.vault).context('SessionStart', text)
        t.tool('Read', file_path=self.note(companion + 'Kurallar.md'))
        t.tool('Bash', command=f'cd "{companion[:-1]}" && cat Core.md')
        t.tool('Read', file_path=self.note('knowledge/concepts/ilgili.md'))
        t.write(self.folder / 's.jsonl')
        main = self.report()['main']
        full, clipped = main['companion']['full'], main['companion']['clipped']
        self.assertEqual(full['all']['suggested'], 2)
        self.assertEqual(set(full) - {'all'}, {'Core.md', 'Threads.md'})
        self.assertEqual(full['Core.md']['opened_read_grep'], 0)
        self.assertEqual(full['Core.md']['opened_with_shell'], 1)
        self.assertEqual(clipped['Kurallar.md']['opened_read_grep'], 1)
        self.assertEqual(main['knowledge_map']['suggested'], 1)
        self.assertEqual(main['ranked']['all']['suggested'], 2)
        self.assertEqual(main['ranked']['by_rank']['1']['opened_read_grep'], 1)
        self.assertEqual(main['ranked']['by_rank']['2']['opened_read_grep'], 0)
        self.assertEqual(main['latest_receipt']['suggested'], 1)
        # The bare 'Core.md' resolved against the cd target must not count as an unsuggested note.
        self.assertEqual(main['unsuggested_opened']['with_shell'], {'opens': 0, 'distinct_notes': 0})

    def test_bare_file_name_outside_the_vault_is_another_file(self):
        code = Path(self.tmp.name) / 'kod'
        t = Transcript(code).prompt('soru', origin={'kind': 'human'})
        t.records('UserPromptSubmit', 'projeler/README.md', 'projeler/plan.md')
        t.tool('Bash', command='cat README.md')  # the code repo's own README
        t.tool('Bash', command=f'cat {code}/plan.md')
        t.write(self.folder / 'a.jsonl')
        self.assertEqual(self.report()['main']['ranked']['all']['opened_with_shell'], 0)
        t.tool('Bash', command=f'cd "{self.vault}/projeler" && head -5 plan.md')
        t.write(self.folder / 'a.jsonl')
        self.assertEqual(self.report()['main']['ranked']['all']['opened_with_shell'], 1)

    def test_reverse_direction(self):
        t = Transcript(self.vault)
        t.tool('Read', file_path=self.note('knowledge/concepts/onceden.md'))  # no V3 context yet
        t.prompt('soru', origin={'kind': 'human'}).records('UserPromptSubmit', 'knowledge/concepts/a.md')
        t.tool('Read', file_path=self.note('knowledge/concepts/a.md'))
        t.tool('Read', file_path=self.note('knowledge/concepts/x.md'))
        t.tool('Read', file_path=self.note('knowledge/concepts/x.md'))
        t.tool('Read', file_path=self.note('.agents/skills/beyin/SKILL.md'))
        t.tool('Read', file_path='/tmp/baska-yer/not.md')
        t.tool('Bash', command='rg -n port knowledge/concepts/y.md')
        t.write(self.folder / 's.jsonl')
        reverse = self.report()['main']['unsuggested_opened']
        self.assertEqual(reverse['read_grep'], {'opens': 2, 'distinct_notes': 1})
        self.assertEqual(reverse['with_shell'], {'opens': 3, 'distinct_notes': 2})

    def test_synthetic_turns_use_the_hook_classifier(self):
        self.assertIs(usage.is_synthetic_prompt, hook.is_synthetic_prompt)
        t = Transcript(self.vault)
        t.prompt('<task-notification>\n<task-id>b1</task-id>\n</task-notification>')  # older transcript, no origin
        t.records('UserPromptSubmit', 'knowledge/concepts/a.md')
        t.prompt('alt ajan bitti', origin={'kind': 'task-notification'}, meta=True)
        t.records('UserPromptSubmit', 'knowledge/concepts/b.md')
        t.prompt([{'type': 'text', 'text': 'gercek soru'}], origin={'kind': 'human'})
        t.records('UserPromptSubmit', 'knowledge/concepts/c.md')
        t.tool('Read', file_path=self.note('knowledge/concepts/a.md'))
        t.write(self.folder / 's.jsonl')
        main = self.report()['main']
        self.assertEqual(main['contexts'], {'SessionStart': 0, 'UserPromptSubmit': 1, 'UserPromptSubmit_synthetic': 2})
        self.assertEqual(main['synthetic_turns']['suggested'], 2)
        self.assertEqual(main['synthetic_turns']['opened_read_grep'], 1)
        self.assertEqual(main['ranked']['all']['suggested'], 1)

    def test_subagent_transcripts_are_counted_separately(self):
        Transcript(self.vault).records('SessionStart', 'knowledge/concepts/a.md').write(self.folder / 'oturum.jsonl')
        sub = Transcript(self.vault).prompt('gorev', origin={'kind': 'human'})
        sub.records('UserPromptSubmit', 'knowledge/concepts/a.md')
        sub.tool('Read', file_path=self.note('knowledge/concepts/a.md'))
        sub.write(self.folder / 'oturum' / 'subagents' / 'agent-1.jsonl')
        report = self.report()
        self.assertEqual(report['main']['transcripts'], 1)
        self.assertEqual(report['main']['ranked']['all']['opened_read_grep'], 0)
        self.assertEqual(report['subagent']['transcripts'], 1)
        self.assertEqual(report['subagent']['ranked']['all']['opened_read_grep'], 1)
        self.assertEqual(report['subagent']['vault_note_opens']['read_grep'], 1)

    def test_broken_and_unknown_records_are_skipped_and_counted(self):
        t = Transcript(self.vault)
        t.raw('{"type":"user","message":')  # cut-off line
        t.raw('[{"type": "user"}]')
        t.context('SessionStart', 'baska bir kancanin metni')
        t.context('UserPromptSubmit', JSON_PREFIX + '{"records": [')
        t.raw(line({'type': 'attachment', 'attachment': {'type': 'hook_additional_context', 'content': {'x': 1},
                                                          'hookEvent': 'SessionStart'}}))
        t.raw(line({'type': 'assistant', 'message': {'content': [{'type': 'tool_use', 'name': 'Read', 'input': 'x'}]}}))
        t.records('SessionStart', 'knowledge/concepts/a.md')
        t.tool('Read', file_path=self.note('knowledge/concepts/a.md'))
        t.write(self.folder / 's.jsonl')
        report = self.report()
        skipped = report['skipped']
        self.assertEqual(skipped['malformed_lines'], 1)
        self.assertEqual(skipped['unrecognized_records'], 1)
        self.assertEqual(skipped['other_hook_contexts'], 1)
        self.assertEqual(skipped['unrecognized_contexts'], 2)
        self.assertEqual(skipped['unrecognized_tool_inputs'], 1)
        self.assertEqual(report['main']['ranked']['all']['opened_read_grep'], 1)

    def test_days_window_uses_file_time(self):
        Transcript(self.vault).records('SessionStart', 'knowledge/concepts/a.md').write(self.folder / 'yeni.jsonl')
        old = Transcript(self.vault).records('SessionStart', 'knowledge/concepts/b.md').write(self.folder / 'eski.jsonl')
        stamp = time.time() - 20 * 86400
        os.utime(old, (stamp, stamp))
        self.assertEqual(self.report(days=14)['main']['transcripts'], 1)
        self.assertEqual(self.report(days=0)['main']['transcripts'], 2)

    def test_names_stay_out_unless_asked_and_nothing_is_written(self):
        t = Transcript(self.vault).prompt('soru', origin={'kind': 'human'})
        t.records('UserPromptSubmit', f'knowledge/concepts/{SECRET}.md')
        t.tool('Bash', command=f'python3 beyin.py note-read knowledge/concepts/{SECRET}.md')
        t.tool('Read', file_path=self.note(f'knowledge/concepts/{SECRET}-iki.md'))
        t.write(self.folder / 's.jsonl')
        before = snapshot(Path(self.tmp.name))
        script = ROOT / 'scripts/evaluate_v3_usage.py'
        env = inherited_env(CLAUDE_CONFIG_DIR=str(self.config), PYTHONIOENCODING='utf-8')
        outputs = {}
        for flags in ([], ['--human'], ['--names'], ['--names', '--human']):
            result = subprocess.run([sys.executable, str(script), '--vault', str(self.vault), *flags],
                                    cwd=self.tmp.name, env=env, capture_output=True, timeout=60)
            self.assertEqual(result.returncode, 0, result.stderr.decode('utf-8', 'replace'))
            outputs[' '.join(flags)] = result.stdout.decode('utf-8')
        ranked = json.loads(outputs[''])['main']['ranked']['all']
        self.assertEqual(ranked['suggested'], 1)
        self.assertEqual(ranked['attempted_note_read'], 1)
        self.assertIn('note-read', outputs['--human'])
        for key in ('', '--human'):
            self.assertNotIn(SECRET, outputs[key])
            self.assertNotIn('concepts/', outputs[key])
            self.assertNotIn(str(self.vault), outputs[key])
        named = json.loads(outputs['--names'])['main']['names']
        self.assertEqual(named['suggested'][0]['source'], f'knowledge/concepts/{SECRET}.md')
        self.assertEqual(named['unsuggested_opened'][0]['source'], f'knowledge/concepts/{SECRET}-iki.md')
        self.assertIn(SECRET, outputs['--names --human'])
        self.assertEqual(snapshot(Path(self.tmp.name)), before)

    def test_parses_the_hooks_own_output(self):
        """The fixtures imitate the format; this ties the parser to the code that writes it."""
        import beyin_v3 as runtime
        import beyin_v3_companion as companion
        store = runtime.MemoryStore(Path(self.tmp.name) / 'runtime', self.vault)
        self.addCleanup(lambda: getattr(store, 'close', lambda: None)())
        bodies = {'Core.md': '# Kimlik\nkisa\n[parantezli satir]\n',
                  'Kurallar.md': '# Kurallar\n' + ''.join(f'- kural {i}: uzun bir kural metni burada.\n' for i in range(200)),
                  'Last-Session.md': '# Son oturum\nprototip denendi\n'}
        notes = dict({f'🔮 850-Companion/{name}': body for name, body in bodies.items()},
                     **{'knowledge/concepts/yedekleme.md': '# Yedekleme\nYedekleme zirkon kovasina her gece yazar.\n'})
        for source, body in notes.items():
            (self.vault / source).parent.mkdir(parents=True, exist_ok=True)
            (self.vault / source).write_text(body, encoding='utf-8')
            store.ingest({'id': source, 'kind': 'note', 'status': 'active', 'text': body, 'source': source,
                          'updated_at': '2026-09-18T10:00:00Z'})
        from beyin_v3_sync import SyncEngine
        SyncEngine(self.vault, Path(self.tmp.name) / 'runtime').receipt(
            'son', 'kisa', ['knowledge/concepts/yedekleme.md'], 'claude')
        receipt_source = 'receipts/' + hashlib.sha256(b'son').hexdigest() + '.md'
        receipt = hook.receipt_context(self.vault, Path(self.tmp.name) / 'runtime')
        opening = companion.context(store, 6000, 'oturum', 'claude', 'yedekleme kovasi', receipt)
        items = usage.parse_context(opening)
        kinds = {(kind, source, detail) for kind, source, detail in items}
        self.assertIn(('companion', '🔮 850-Companion/Core.md', 'full'), kinds)
        self.assertIn(('companion', '🔮 850-Companion/Kurallar.md', 'clipped'), kinds)
        self.assertIn(('ranked', 'knowledge/concepts/yedekleme.md', 1), kinds)
        self.assertIn(('receipt', receipt_source, None), kinds)
        turn = store.context_for('claude', 'yedekleme zirkon kovasi', budget_chars=2000, strict=True)
        text, delivered = runtime.render_context(turn, 2000, prefix=JSON_PREFIX, suffix=receipt)
        self.assertTrue(delivered['records'])
        self.assertEqual(usage.parse_context(text)[0], ('ranked', 'knowledge/concepts/yedekleme.md', 1))
        self.assertEqual(usage.parse_context(text)[-1], ('receipt', receipt_source, None))

    def test_release_contains_runtime_usage_but_not_transcript_evaluator(self):
        builder = importlib.util.spec_from_file_location('beyin_release_builder', ROOT / 'scripts/build_v3_release.py')
        module = importlib.util.module_from_spec(builder)
        builder.loader.exec_module(module)
        target = Path(self.tmp.name) / 'paket.zip'
        with contextlib.redirect_stdout(io.StringIO()):
            module.build(target, '3.0.0')
        with zipfile.ZipFile(target) as archive:
            names = archive.namelist()
            self.assertIn('template/.claude/scripts/beyin_v3_usage.py', names)
            self.assertNotIn('evaluate_v3_usage.py', {Path(name).name for name in names})

    def test_utf16_units_converts_ascii_unicode_and_surrogates(self):
        """utf16_units properly extracts 16-bit code units including surrogate pairs (#172)."""
        self.assertEqual(usage.utf16_units(''), [])
        self.assertEqual(usage.utf16_units('abc'), [97, 98, 99])
        self.assertEqual(usage.utf16_units('türkçe'), [116, 252, 114, 107, 231, 101])
        # Emoji 😀 (U+1F600) splits into high surrogate 0xD83D (55357) and low surrogate 0xDE00 (56832)
        self.assertEqual(usage.utf16_units('😀'), [55357, 56832])
        # Mixed string
        self.assertEqual(usage.utf16_units('A😀B'), [65, 55357, 56832, 66])
        # Lone surrogate with surrogatepass
        self.assertEqual(usage.utf16_units('\ud800'), [0xd800])


class HermesUsageReport(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix='v3-hermes-usage-')
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.vault = self.base / 'vault'
        self.folder = self.base / 'transcripts'
        self.state = self.base / 'sentetik #1% state.db'

    def open_fixture(self, *, version=33, with_api_content=True, wal=False):
        db = sqlite3.connect(self.state)
        self.addCleanup(db.close)
        if wal:
            self.assertEqual(db.execute('PRAGMA journal_mode=WAL').fetchone(), ('wal',))
            db.execute('PRAGMA wal_autocheckpoint=0')
        sidecar = ', api_content TEXT' if with_api_content else ''
        db.executescript(f'''
            CREATE TABLE schema_version (version INTEGER NOT NULL);
            CREATE TABLE sessions (id TEXT PRIMARY KEY, source TEXT NOT NULL,
                                   cwd TEXT, started_at REAL NOT NULL);
            CREATE TABLE messages (id INTEGER PRIMARY KEY AUTOINCREMENT,
                                   session_id TEXT NOT NULL REFERENCES sessions(id),
                                   role TEXT NOT NULL, content TEXT, tool_call_id TEXT,
                                   tool_calls TEXT, tool_name TEXT, timestamp REAL NOT NULL{sidecar});
        ''')
        db.execute('INSERT INTO schema_version VALUES (?)', (version,))
        db.execute('INSERT INTO sessions VALUES (?, ?, ?, 1)', ('s1', 'telegram', str(self.vault)))
        db.commit()
        return db

    def message(self, db, role, *, content=None, api_content=None, tool_calls=None,
                tool_name=None, tool_call_id=None, session='s1', timestamp=1):
        db.execute('''INSERT INTO messages (session_id, role, timestamp, content, api_content,
                                            tool_calls, tool_name, tool_call_id)
                      VALUES (?, ?, ?, ?, ?, ?, ?, ?)''',
                   (session, role, timestamp, content, api_content, tool_calls, tool_name, tool_call_id))

    def call(self, db, path, call_id, *, session='s1', timestamp=1):
        self.message(db, 'assistant', session=session, timestamp=timestamp, tool_calls=line([{
            'id': 'id-' + call_id, 'call_id': call_id, 'response_item_id': 'item-' + call_id,
            'type': 'function', 'function': {'name': 'read_file', 'arguments': line({'path': str(path), 'limit': 20})},
        }]))

    def result(self, db, call_id, *, session='s1', content=None):
        if content is None:
            content = line({'content': '1|# Sentetik not', 'file_size': 14, 'is_binary': False,
                            'is_image': False, 'not_found': False, 'total_lines': 1, 'truncated': False})
        self.message(db, 'tool', session=session, tool_name='read_file', tool_call_id=call_id, content=content)

    def suggest(self, db, *sources):
        prompt = 'Sentetik soru'
        context = JSON_PREFIX + line({'records': [{'source': source} for source in sources]})
        self.message(db, 'user', content=prompt, api_content=prompt + '\n\n' + context)

    def cli(self, *flags):
        output = io.StringIO()
        with contextlib.redirect_stdout(output), patch.object(usage.time, 'monotonic', return_value=0):
            usage.main(['--vault', str(self.vault), '--projects-dir', str(self.folder), '--days', '0', *flags])
        return output.getvalue().encode('utf-8')

    def hermes(self, *flags):
        return json.loads(self.cli('--hermes-state', str(self.state), *flags))['hermes']

    def test_no_hermes_option_preserves_claude_output_bytes(self):
        Transcript(self.vault).prompt('sentetik soru').records('UserPromptSubmit', 'notes/ornek.md').tool(
            'Read', file_path=str(self.vault / 'notes/ornek.md')).write(self.folder / 's.jsonl')
        # Hashes of the pre-change CLI output with the elapsed clock fixed.
        for flags, digest in CLAUDE_OUTPUT_HASHES.items():
            with self.subTest(flags=flags):
                self.assertEqual(hashlib.sha256(self.cli(*flags)).hexdigest(), digest)

    def test_hermes_suggestions_and_unverified_tool_rows(self):
        db = self.open_fixture()
        self.suggest(db, 'notes/örnek.md', 'notes/örnek.md')
        self.message(db, 'assistant', tool_calls='{"unknown":"notes/örnek.md"}')
        self.message(db, 'tool', tool_name='read_file', tool_call_id='sentetik-1', content='sentetik sonuç')
        self.suggest(db, 'notes/başka.md')
        self.message(db, 'assistant', tool_calls='{"unknown":"notes/ilgisiz.md"}')
        self.message(db, 'tool', tool_name='read_file', tool_call_id='sentetik-2', content='sentetik sonuç')
        # A literal marker typed by the user must contribute no sources.
        quoted = JSON_PREFIX + line({'records': [{'source': 'notes/sahte.md'}]})
        self.message(db, 'user', content=quoted, api_content=quoted + '\n\n' + 'Sentetik bellek bloğu')
        db.commit()

        data = self.hermes()
        self.assertEqual(data['status'], 'ok')
        self.assertEqual(data['suggested'], 2)
        self.assertEqual(data['skipped'], 4)
        self.assertEqual(data['read_file_attempts'], 0)
        self.assertEqual(data['rate_read_file_attempt'], 0)
        self.assertEqual(data['by_source']['telegram']['suggested'], 2)
        self.assertEqual(data['by_source']['telegram']['skipped'], 4)
        human = self.cli('--hermes-state', str(self.state), '--human').decode('utf-8')
        self.assertIn('[Hermes]', human)
        self.assertIn('telegram', human)
        self.assertNotIn('notes/', human)
        self.assertNotIn('notes/', json.dumps(data))
        self.assertEqual({item['source'] for item in self.hermes('--names')['names']['suggested']},
                         {'notes/örnek.md', 'notes/başka.md'})
        self.assertIn('notes/örnek.md', self.cli('--hermes-state', str(self.state), '--names', '--human').decode('utf-8'))

    def test_hermes_gateway_prefix_with_appended_beyin_context(self):
        db = self.open_fixture()
        prompt = 'Sentetik soru'
        live = '[Yoğunluk notu]\n[Kanal notu]\n\n' + prompt
        context = JSON_PREFIX + line({'records': [{'source': 'notes/örnek.md'}]})
        self.message(db, 'user', content=prompt, api_content=live + '\n\n' + context)
        db.commit()

        data = self.hermes('--names')
        self.assertEqual([item['source'] for item in data['names']['suggested']], ['notes/örnek.md'])
        self.assertEqual(data['by_source']['telegram']['suggested'], 1)
        self.assertEqual(data['skipped'], 0)

    def test_hermes_gateway_prefix_without_appended_context(self):
        db = self.open_fixture()
        prompt = 'Evet'
        self.message(db, 'user', content=prompt, api_content=prompt)
        self.message(db, 'user', content=prompt, api_content='[Evet notu]\n[Kanal notu]\n\n' + prompt)
        quoted = JSON_PREFIX + line({'records': [{'source': 'notes/sahte.md'}]})
        live = '[Sentetik ağ geçidi notu]\n\n' + prompt + '\n\n' + quoted + '\n\n' + prompt
        self.message(db, 'user', content=prompt, api_content=live)
        self.message(db, 'user', content=prompt, api_content=live + '\n\n[Sentetik bellek bloğu]')
        db.commit()

        data = self.hermes()
        self.assertEqual(data['suggested'], 0)
        self.assertEqual(data['skipped'], 0)

    def test_hermes_gateway_prefix_repeated_prompt_uses_the_live_boundary(self):
        db = self.open_fixture()
        prompt = 'Evet'
        quoted = JSON_PREFIX + line({'records': [{'source': 'notes/sahte.md'}]})
        live = '[Sentetik ağ geçidi notu]\n\n' + prompt + '\n\n' + quoted + '\n\n' + prompt
        context = JSON_PREFIX + line({'records': [{'source': 'notes/gerçek.md'}]})
        self.message(db, 'user', content=prompt, api_content=live + '\n\n' + context)
        db.commit()

        data = self.hermes('--names')
        self.assertEqual([item['source'] for item in data['names']['suggested']], ['notes/gerçek.md'])
        self.assertEqual(data['skipped'], 0)

    def test_hermes_skips_sidecars_without_a_clean_message_boundary(self):
        db = self.open_fixture()
        context = JSON_PREFIX + line({'records': [{'source': 'notes/sahte.md'}]})
        self.message(db, 'user', content='', api_content='\n\n' + context)
        self.message(db, 'user', content='Evet', api_content='[Evet]\n[Kanal notu]\n\n' + context)
        db.commit()

        data = self.hermes()
        self.assertEqual(data['suggested'], 0)
        self.assertEqual(data['skipped'], 2)

    def test_hermes_telegram_opened_unopened_and_unsuggested(self):
        db = self.open_fixture()
        self.suggest(db, 'notes/örnek.md', 'notes/örnek.md')
        self.call(db, 'notes/örnek.md', 'first', timestamp=0)  # row id orders a regressing clock
        self.result(db, 'first')
        self.suggest(db, 'notes/açılmamış.md')
        self.call(db, self.vault / 'notes/ilgisiz.md', 'second')
        self.result(db, 'id-second')
        self.call(db, self.base / 'other/notes/örnek.md', 'outside')
        self.result(db, 'outside')
        db.commit()

        data = self.hermes()
        for scope in (data, data['by_source']['telegram']):
            self.assertEqual(scope['suggested'], 2)
            self.assertEqual(scope['opened_read_file'], 1)
            self.assertEqual(scope['rate_read_file'], 0.5)
            self.assertEqual(scope['attempted_read_file'], 1)
            self.assertEqual(scope['rate_read_file_attempt'], 0.5)
            self.assertEqual(scope['vault_note_opens'], 2)
            self.assertEqual(scope['read_file_attempts'], 2)
            self.assertEqual(scope['unsuggested_opened'], {'opens': 1, 'distinct_notes': 1})
            self.assertEqual(scope['skipped'], 0)
        self.assertNotIn('notes/', json.dumps(data))
        self.assertEqual(self.hermes('--names')['names']['unsuggested_opened'],
                         [{'source': 'notes/ilgisiz.md', 'opens': 1}])
        human = self.cli('--hermes-state', str(self.state), '--human').decode('utf-8')
        self.assertIn('%50,0', human)
        self.assertNotIn('notes/', human)

    def test_hermes_known_failures_and_unrecognized_results_are_only_attempts(self):
        db = self.open_fixture()
        cases = {
            'error': line({'error': 'Sentetik hata'}),
            'not-found': line({'not_found': True}),
            'blocked': line({'success': False, 'note': 'Sentetik engel'}),
            'directory': line({'is_directory': True, 'content': 'Sentetik liste'}),
            'dedup': line({'status': 'unchanged', 'dedup': True, 'content_returned': False}),
            'plain': 'Sentetik düz metin',
            'other': line({'content': 'Sentetik bilinmeyen biçim'}),
        }
        self.suggest(db, *(f'notes/{key}.md' for key in (*cases, 'missing')))
        for key, content in cases.items():
            self.call(db, f'notes/{key}.md', key)
            self.result(db, key, content=content)
        self.call(db, 'notes/missing.md', 'missing')
        db.commit()

        data = self.hermes()
        self.assertEqual(data['read_file_attempts'], 8)
        self.assertEqual(data['attempted_read_file'], 8)
        self.assertEqual(data['unverified_read_file_attempts'], 3)
        self.assertEqual(data['opened_read_file'], 0)
        self.assertEqual(data['vault_note_opens'], 0)
        self.assertEqual(data['skipped'], 2)

    def test_hermes_never_pairs_across_sessions_or_user_turns(self):
        db = self.open_fixture()
        db.execute('INSERT INTO sessions VALUES (?, ?, ?, 1)', ('s2', 'local', str(self.vault)))
        self.call(db, 'notes/önce.md', 'before')
        self.result(db, 'before')
        self.suggest(db, 'notes/önce.md', 'notes/sonra.md')
        self.call(db, 'notes/sonra.md', 'late')
        self.result(db, 'late', session='s2')
        self.message(db, 'user', content='Yeni sentetik tur')
        self.result(db, 'late')
        db.commit()

        data = self.hermes()
        self.assertEqual(data['attempted_read_file'], 1)
        self.assertEqual(data['opened_read_file'], 0)
        self.assertEqual(data['vault_note_opens'], 1)
        self.assertEqual(data['unsuggested_opened']['opens'], 0)
        self.assertEqual(data['unverified_read_file_attempts'], 1)
        self.assertEqual(data['by_source']['telegram']['skipped'], 1)
        self.assertEqual(data['by_source']['local']['skipped'], 1)

    def test_hermes_does_not_credit_a_result_with_a_reused_id(self):
        db = self.open_fixture()
        self.suggest(db, 'notes/örnek.md')
        self.call(db, 'notes/örnek.md', 'reused')
        self.message(db, 'assistant', tool_calls=line([{'call_id': 'reused', 'function': 'unknown'}]))
        self.result(db, 'reused')
        db.commit()

        data = self.hermes()
        self.assertEqual(data['attempted_read_file'], 1)
        self.assertEqual(data['opened_read_file'], 0)
        self.assertEqual(data['unverified_read_file_attempts'], 1)
        self.assertEqual(data['skipped'], 2)

    def test_hermes_rejects_unknown_schema_version_without_rates(self):
        self.open_fixture(version=34)
        report = self.hermes()
        self.assertEqual(set(report), {'status', 'reason'})
        self.assertEqual(report['status'], 'unsupported')
        self.assertIn('schema_version', report['reason'])
        self.assertIn('desteklenmiyor', self.cli('--hermes-state', str(self.state), '--human').decode('utf-8'))

    def test_hermes_rejects_missing_required_column_without_rates(self):
        self.open_fixture(with_api_content=False)
        report = self.hermes()
        self.assertEqual(set(report), {'status', 'reason'})
        self.assertEqual(report['status'], 'unsupported')
        self.assertIn('messages.api_content', report['reason'])

    def test_hermes_leaves_database_bytes_and_mtime_unchanged(self):
        db = self.open_fixture()
        self.suggest(db, 'notes/örnek.md')
        db.commit()
        db.close()
        before = snapshot(self.base), self.state.stat().st_mtime_ns
        self.assertEqual(self.hermes()['suggested'], 1)
        self.assertEqual((snapshot(self.base), self.state.stat().st_mtime_ns), before)

    def test_hermes_reads_committed_rows_in_wal(self):
        db = self.open_fixture(wal=True)
        db.execute('PRAGMA wal_checkpoint(TRUNCATE)')
        self.suggest(db, 'notes/örnek.md')
        db.commit()
        wal = self.state.with_name(self.state.name + '-wal')
        shm = self.state.with_name(self.state.name + '-shm')
        self.assertGreater(wal.stat().st_size, 0)
        self.assertTrue(shm.is_file())
        before = snapshot(self.base), self.state.stat().st_mtime_ns
        self.assertEqual(self.hermes()['suggested'], 1)
        after, mtime = snapshot(self.base), self.state.stat().st_mtime_ns
        # SQLite's WAL index can change as readers coordinate via shared memory.
        self.assertIn(shm.name, after)
        after[shm.name] = before[0][shm.name]
        self.assertEqual((after, mtime), before)

    def test_hermes_does_not_create_missing_wal_sidecars(self):
        db = self.open_fixture(wal=True)
        db.close()
        before = snapshot(self.base)
        self.assertEqual(set(before), {self.state.name})
        self.assertEqual(self.hermes()['status'], 'unsupported')
        self.assertEqual(snapshot(self.base), before)


def snapshot(root):
    return {str(p.relative_to(root)): (hashlib.sha256(p.read_bytes()).hexdigest() if p.is_file() else None)
            for p in sorted(root.rglob('*')) if '__pycache__' not in p.parts}


if __name__ == '__main__':
    unittest.main()
