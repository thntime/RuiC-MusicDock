"""前端歌词同步回归：前奏阶段和回退不能停在“正在加载歌词…”。"""

from __future__ import annotations

import subprocess
from pathlib import Path
from textwrap import dedent

ROOT = Path(__file__).resolve().parents[1]


def test_lyrics_prelude_and_seek_back(tmp_path: Path):
    harness = tmp_path / "lyrics_sync_check.js"
    harness.write_text(
        dedent(
            r"""
            const fs = require('fs');
            const vm = require('vm');
            let src = fs.readFileSync('web/app.js', 'utf8');
            src = src.replace(/\ninit\(\);\s*$/, '\n');
            const lyricNode = { textContent: '' };
            const document = {
              querySelector() { return lyricNode; },
              querySelectorAll() { return []; },
            };
            const context = {
              document,
              navigator: { userAgent: '' },
              window: {},
              localStorage: { getItem() { return null; }, setItem() {} },
              console,
            };
            vm.createContext(context);
            const checks = `
            const parsed = parseLrc('[00:44.420]素胚勾勒出青花\\n[00:46.480]笔锋浓转淡\\n');
            if (parsed.length !== 2 || parsed[0].time !== 44.42) throw new Error('parseLrc');
            state.lyrics.lines = [{ time: 44.42, text: '素胚勾勒出青花' }];
            state.lyrics.active = -1;
            syncLyrics(0, true);
            if (document.querySelector('#lyricsText').textContent !== '♪ 前奏…')
              throw new Error('prelude: ' + document.querySelector('#lyricsText').textContent);
            syncLyrics(45, true);
            if (document.querySelector('#lyricsText').textContent !== '素胚勾勒出青花')
              throw new Error('first line: ' + document.querySelector('#lyricsText').textContent);
            syncLyrics(0, false);
            if (document.querySelector('#lyricsText').textContent !== '♪ 前奏…')
              throw new Error('seek back: ' + document.querySelector('#lyricsText').textContent);
            console.log('lyrics sync cases ok');
            `;
            vm.runInContext(src + '\n' + checks, context);
            """
        ).lstrip(),
        encoding="utf-8",
    )
    result = subprocess.run(
        ["node", str(harness)],
        cwd=ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    assert result.returncode == 0, result.stderr or result.stdout
