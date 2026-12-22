# rank-and-cite

A skill for **Claude Code** and **Codex** that improves a website's SEO, GEO and AEO: it measures the site, fixes the code, and measures again.

- **SEO**: found in Google, Bing and Yandex
- **GEO**: cited by ChatGPT, Claude, Perplexity and Gemini
- **AEO**: used as the direct answer to a question

[Русский](#русский) · [O'zbekcha](#ozbekcha)

## Install

Claude Code:

```bash
git clone https://github.com/Kamron5505/rank-and-cite ~/.claude/skills/rank-and-cite
```

Codex:

```bash
git clone https://github.com/Kamron5505/rank-and-cite ~/.agents/skills/rank-and-cite
```

Then ask: *"Improve the SEO, GEO and AEO of https://example.com, the code is in this repo."*

## Use the script alone

Python 3.9+, no dependencies, no API keys.

```bash
python3 scripts/audit.py https://example.com
python3 scripts/audit.py https://a.com https://b.com        # compare two sites
python3 scripts/audit.py https://example.com --origin http://localhost:3000   # test a build before deploy
python3 scripts/audit.py https://example.com --fail-on high   # in CI
```

It finds problems that a check in the browser misses, because it reads the HTML before JavaScript runs:

- text streamed into a hidden element, so AI crawlers see a loading skeleton
- made-up URLs that return 200 instead of 404, checked in every section
- languages promised in schema that have no URL
- `noindex` on pages listed in the sitemap
- build time passed off as an edit date in the sitemap
- a server that refuses AI crawlers

There is no overall score. You get findings with the affected URLs.

## Limits

It does not measure speed, backlinks, rankings or real AI citations, and it does not run JavaScript. Bot access is tested by user agent only. Use PageSpeed Insights and Search Console next to it.

## Русский

Skill для Claude Code и Codex. Проверяет сайт, исправляет код и проверяет ещё раз. Умеет сравнивать два сайта. Скрипту нужен только Python 3.9+. После установки напиши: «Улучши SEO, GEO и AEO сайта https://example.com, код в этом репозитории».

## O'zbekcha

Claude Code va Codex uchun skill. Saytni tekshiradi, kodni tuzatadi va qayta tekshiradi. Ikki saytni solishtira oladi. Skript uchun faqat Python 3.9+ kerak. O'rnatgandan keyin yozing: «https://example.com saytining SEO, GEO va AEO'sini yaxshila, kod shu repozitoriyda».

## Development

```bash
python3 -m unittest discover -s tests
```

MIT license.
