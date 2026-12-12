"""Compile ../tokens.json into tokens.css. Run: python3 build-tokens-css.py [output path]. Python 3.8+, no packages.

Cairn writes the result twice: handoff/tokens.css (no argument) and ui/src/tokens.css
(`python3 docs/design-system/handoff/build-tokens-css.py ui/src/tokens.css`); tests/test_ui_design_system.py
checks both. The dark theme is only `[data-theme="dark"]`: the app sets the attribute itself, also for "System"
(from matchMedia), so there is no `prefers-color-scheme` copy of the dark tokens (ADR 0061).
"""
import json, re, sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
src = HERE.parent / 'tokens.json'
dst = Path(sys.argv[1]) if len(sys.argv) > 1 else HERE / 'tokens.css'
t = json.loads(src.read_text())

def cv(v):
    m = re.fullmatch(r'\{(.+)\}', v)
    return f'var(--{m.group(1)})' if m else v

themes = [th['id'] for th in t['color']['themes']]
first = themes[0]
L = ['/* Cairn — generated from tokens.json. Do not edit by hand: change tokens.json and regenerate. */', '']

def theme_block(th, base):
    out = []
    for tok in t['color']['tokens']:
        v = tok['value']
        if isinstance(v, str):
            if base:
                out.append(f'  --{tok["name"]}: {cv(v)};')
        else:
            if th in v and (base or v.get(th) != v.get(first)):
                out.append(f'  --{tok["name"]}: {cv(v[th])};')
            elif base:
                out.append(f'  --{tok["name"]}: {cv(v[first])};')
    for tok in t['shadow']['tokens']:
        v = tok['value']
        if isinstance(v, str):
            if base:
                out.append(f'  --{tok["name"]}: {v};')
        elif th in v:
            out.append(f'  --{tok["name"]}: {v[th]};')
    return out

L.append(f':root, [data-theme="{first}"] {{')
L.append('  color-scheme: light;')
L += theme_block(first, True)
L.append('}')
L.append('')
for th in themes[1:]:
    blk = theme_block(th, False)
    L.append(f'[data-theme="{th}"] {{')
    L.append(f'  color-scheme: {th};')
    L += blk
    L.append('}')
    L.append('')

L.append(':root {')
for famname in ('spacing', 'radius', 'stroke', 'size', 'zIndex', 'duration', 'easing'):
    for tok in t[famname]['tokens']:
        L.append(f'  --{tok["name"]}: {tok["value"]};')
for k, v in t['type']['families'].items():
    L.append(f'  --font-{k}: {v};')
L.append('}')
L.append('')
L.append('/* Motion only shows a state change. People who ask for less motion get none. */')
L.append('@media (prefers-reduced-motion: reduce) {')
L.append('  :root { --duration-fast: 0ms; --duration-base: 0ms; --duration-slow: 0ms; }')
L.append('}')
L.append('')
for g in t['type']['groups']:
    for s in g['styles']:
        fam = s.get('family', g['family'])
        L.append(f'.{s["name"]} {{ font-family: var(--font-{fam}); font-size: {s["fontSize"]}; line-height: {s["lineHeight"]}; font-weight: {s["fontWeight"]};' + (f' letter-spacing: {s["letterSpacing"]};' if 'letterSpacing' in s else '') + ' }')
L.append('')
dst.parent.mkdir(parents=True, exist_ok=True)
dst.write_text('\n'.join(L))
print(dst, len('\n'.join(L)), 'bytes')
