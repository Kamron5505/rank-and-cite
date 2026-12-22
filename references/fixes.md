# Fixes by finding

Codes match `scripts/audit.py`. Examples use Next.js App Router; the idea applies elsewhere. Check the docs of the installed version first.

## Reachable and indexable

| Code | Fix |
|---|---|
| `home-status`, `page-status` | Fix the page, or remove it from the sitemap and redirect it if it moved |
| `noindex` | Find why. A frequent cause: the API failed and the code treated it as "not found" (see below) |
| `soft-404` | Return a real 404. In Next.js a `loading.tsx` above the page sends HTTP 200 before `notFound()` runs |
| `bot-refused` | Allow the crawler in the CDN or firewall. The script changes only the user agent; IP rules need the CDN log |
| `robots-blocks-ai` | Ask the owner. Search bots (`OAI-SearchBot`, `PerplexityBot`) and training bots (`GPTBot`, `Google-Extended`) are separate choices |
| `sitemap-*` | List only canonical, indexable, 200 URLs. Use real edit dates or omit `lastmod` |

### An outage must not remove pages from search

Wrong: any API error becomes "not found" plus `noindex`. Right: only a real "not found" answer from your own API does.

```ts
const res = await fetch(url, { next: { revalidate: 3600 } });
if (res.ok) return (await res.json()).data;
// A hosting platform can also answer 404 when the app is down: check the body is yours.
const body = await res.json().catch(() => null);
if (res.status === 404 && body?.success === false) return null; // -> notFound()
throw new Error(`API ${res.status}`); // cached page stays, or 5xx: crawlers retry later
```

## Content present in the HTML

`content-hidden`: with streamed SSR the page arrives as a skeleton plus `<div hidden id="S:0">` that JavaScript swaps in. Google renders it. Many AI crawlers do not.

- Next.js: a root `app/loading.tsx` wraps **every** route. Delete it, or move it to the private routes that need it.
- Make public routes static or ISR (`generateStaticParams`, returning `[]` if IDs are unknown at build time).
- Put `<Suspense>` around the slow widget, not around the article.

`content-thin`: fetch data on the server and pass it to the client component as initial props.

`title-late`: metadata is streamed after `<head>`. Static/ISR pages do not have this problem. For dynamic routes add AI crawlers to `htmlLimitedBots`; this **replaces** the default list, so keep the default names too.

## Titles, headings, languages

- `title-long`: main words first, about 60 characters including the brand. Keep the long version as H1.
- `h1-missing`, or an H1 that is only a slogan: the H1 must name what the page offers. The slogan can stay next to it.
- `*-duplicate`: write a unique value from what differs on that page.
- `canonical-other`: normally each page points to itself. An inherited canonical to the homepage removes pages from the index.
- `language-no-url`: a language switch in `localStorage` is invisible to search. Give each language a URL (`/ru/...`) with translated body text, `lang`, a self canonical, and `hreflang` in both directions. If there is no translation yet, remove the claim from schema.

## Entity data

One Organization node with a stable `@id` (`https://site/#organization`), referenced by other nodes. Fill `name`, `url`, `logo`, `description`, `address`, `telephone`, `founder`, `sameAs` with real values that match the visible contacts and the Google/Yandex business profile. Use the most specific true type.

Add `Service`, `Course`, `Product`, `Article` or `BreadcrumbList` where the page is about that thing. FAQPage and HowTo rarely give rich results in Google now; keep them only as a faithful description of visible content.

## llms.txt

Optional. No major search engine has confirmed using it for ranking. Generate it from the same data as the pages so it does not go stale. Do it last.
