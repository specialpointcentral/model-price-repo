# model-price-repo

Filtered model pricing data for CRS and sub2api projects. Syncs from the upstream [litellm](https://github.com/BerriAI/litellm) pricing file on a schedule, applying configurable prefix filters to keep only the models you actually use.

## How it works

A GitHub Actions workflow runs every 10 minutes (and on manual trigger):

1. Downloads the full `model_prices_and_context_window.json` from litellm
2. Filters models by the prefix rules in `config.json`, then picks up models that
   upstream only publishes under a provider prefix (`provider_sources`, e.g.
   `gemini/gemini-4-neon` → `gemini-4-neon`)
3. Merges into the existing output (additive — never removes models). With
   `update_existing: true`, every model upstream provides is rebuilt from upstream
   on each run, so upstream price changes (and removed fields) are picked up
4. Restores missing historical entries and fields from `legacy_model_prices.json`
5. Auto-fills configured cache prices and applies custom model definitions
6. Replaces complete entries listed in `price_overrides.json`
7. Materializes upstream and configured aliases from their final source entries
8. Writes the output JSON + SHA-256 hash, committing only if content changed

The transformation order is deliberately fixed:

```text
fetch/filter/provider sources/merge -> historical fallbacks -> cache auto-fill -> custom models -> managed whole-entry replacement -> aliases -> JSON/SHA-256
```

Gemini 4's LiteLLM entries use provider-prefixed names. The catalog keeps the
`gemini/` and `vertex_ai/` Gemini 4 entries and also publishes unprefixed names
for Argon, Carbon, their low/medium/high thinking levels, and their Cyber
Permissive variants. The unprefixed ordinary models copy Gemini API data; the
Cyber variants copy Vertex AI data. Those provider-prefixed sources and
`claude-fable-5-2` are refreshed on each sync, and upstream `alias_of` entries
are expanded into priced entries. Selected upstream cards must contain positive
input, output and cache prices before they can replace existing prices.

The ordinary Gemini 4 Argon and Carbon entries use Google's non-promotional
global token rates: $4 input, $20 output, and $0.20 cached input per million
tokens. [Google's promotional rates](https://cloud.google.com/model-garden/pricing)
apply through November 30, 2026; this catalog deliberately uses the standard
rates now. `config.json.custom_models` pins the token price fields on both the
Gemini API and Vertex AI sources, including their existing batch, priority,
reasoning, audio, and flex fields where applicable. Batch and priority use
Google's published non-promotional rates; existing flex fields use the
half-standard rates published for the Gemini API. Vertex AI Carbon currently
has no flex price fields in LiteLLM. If upstream adds an unreviewed token price
field to any of these four source entries, the sync fails before writing so its
rate can be reviewed instead of silently mixing price policies. The unprefixed
and thinking-level aliases inherit the pinned prices, while metadata continues
to refresh. Cyber Permissive already uses the standard rates and follows its
Vertex AI source. The pinned values are absolute, so a future upstream change
from promotional to standard rates will not double them; update the configuration
if Google changes the standard prices.

`legacy_model_prices.json` contains historical entries from this repository's
pre-rebase catalog that LiteLLM no longer supplies. These records carry historical
or scheduled deprecation dates. Fallback data fills missing models or fields
only; current catalog values are not overwritten. Historical prices do not
establish that a retired model is still offered.

## Site-managed price cards

Most entries continue to follow litellm automatically. Models listed in
[`price_overrides.json`](price_overrides.json) are different: the complete model
entry is maintained by this repository and replaces the synchronized entry
wholesale. This prevents upstream tier fields from being mixed with locally
approved prices.

The managed set is:

- `gpt-5.6-luna`
- `gpt-5.6-terra`
- `gpt-6-luna`
- `gpt-6-sol`
- `gpt-6.1-sol`
- `gpt-6.1-terra`
- `gpt-6-astra`
- `gpt-6.2-sol`
- `gpt-6.2-astra`
- `gpt-6.3-astra`

Aliases are generated after managed replacements. In particular,
`codex-auto-review` always copies the final managed `gpt-5.6-luna` entry, and
upstream's `gpt-astra-latest` alias copies the final managed `gpt-6.3-astra` entry.

When adding or updating a managed model, review the entire entry, including
standard, priority, flex, batch, cache, long-context, endpoint, capability, and
token-limit fields. A managed key must not also exist in
`config.json.custom_models`.

### Precedence (`update_existing: true`)

**Upstream always wins.** For a model that upstream provides (bare key or via
`provider_sources`):

- upstream fields > `custom_models` fields — custom fields only fill fields
  upstream does not have (e.g. a missing `cache_creation_input_token_cost`);
- an alias is skipped once upstream ships a real entry under the alias name.

`custom_models` entries for models upstream does not provide are injected as-is.
Bare upstream keys win over provider-prefixed ones; among `provider_sources`,
earlier entries win.

Entries in `price_overrides.json` are applied after these rules and replace the
whole model entry, so upstream never changes a site-managed price card.

## GPT-6 site pricing policy

The eight GPT-6 / GPT-6.1 / GPT-6.2 / GPT-6.3 managed cards use the approved Standard token
credit ratios, applied separately to the unchanged `gpt-5.6-sol` catalog rates:
$5 input, $0.50 cached input and $30
output per million tokens. These are site-specific billing prices, not official
OpenAI API USD prices or a uniform credits-to-USD conversion.

| Model | Input / 1M | Cached input / 1M | Output / 1M |
| --- | ---: | ---: | ---: |
| `gpt-6-astra` | $12.50 | $1.25 | $75 |
| `gpt-6.3-astra` | $10 | $0.50 | $60 |
| `gpt-6.2-astra` | $10 | $0.50 | $60 |
| `gpt-6.2-sol` | $2.50 | $0.125 | $15 |
| `gpt-6.1-sol` | $2.50 | $0.125 | $15 |
| `gpt-6.1-terra` | $1.25 | $0.0625 | $7.50 |
| `gpt-6-sol` | $2.50 | $0.25 | $15 |
| `gpt-6-luna` | $0.125 | $0.0125 | $0.75 |

For GPT-6.2, the user-approved credit card is 50 / 2.5 / 250 credits for Sol,
200 / 10 / 1,000 for Astra, and 100 / 10 / 500 for the GPT-5.6 Sol baseline
(input / cached input / output per million tokens). Calculate each category
independently: `site price = GPT-5.6 Sol category price * model credits / baseline credits`.
For example, Astra output is `$30 * 1,000 / 500 = $60`, and Sol cached input
is `$0.50 * 2.5 / 10 = $0.125`. GPT-6.3 Astra has the same 200 / 10 / 1,000
credit card as GPT-6.2 Astra on the ChatGPT pricing page, so its Standard
prices are identical. The baseline stays at 100 / 10 / 500 credits even though
the pricing page now lists GPT-5.6 Sol at 125 / 12.5 / 750; that is a deliberate
site markup of 1.25x input / cached input and 1.5x output over the official
GPT-6.3 Astra API rates of $8 / $0.40 / $40.

- **Fast:** `_priority` input, cached-input and output prices are **2.5x** the
  corresponding Standard prices under the approved site policy.
  The same multiplier applies to GPT-6.1, GPT-6.2 and GPT-6.3 cache writes.
- **Ultrafast:** `_ultrafast` input, cached-input and output prices are **8x**
  Standard for `gpt-6-astra`, `gpt-6.1-sol`, `gpt-6.2-sol` and `gpt-6.2-astra`.
  The GPT-6.2 managed cards replace upstream's 2x Fast / 3x Ultrafast prices
  with the approved 2.5x / 8x site policy, including cache-write prices.
  `gpt-6.3-astra` has no Ultrafast tier: neither upstream nor the ChatGPT
  pricing page lists one, so its card has no `_ultrafast` fields.
- As of 2026-12-12 the ChatGPT pricing page lists included-usage multipliers of
  2x Fast for GPT-6.2 Sol, GPT-6.2 Astra and GPT-6.3 Astra, and 6x Ultrafast for
  GPT-6.2 Sol and Astra. The site deliberately keeps 2.5x Fast and 8x Ultrafast
  for these models; this is a confirmed decision, not a missed update.
- **Long context:** retain the existing site policy above 272,000 input tokens.
  `gpt-6-sol`, `gpt-6.1-sol`, `gpt-6.1-terra`, `gpt-6-luna`, `gpt-6.2-sol`,
  `gpt-6.2-astra` and `gpt-6.3-astra` use 2x input / cached-input prices and
  1.5x output prices. The older `gpt-6-astra` has no long-context surcharge;
  `gpt-6.2-astra` and `gpt-6.3-astra` do.
  Apply the speed multiplier to the matching long-context prices as well.
  These multipliers are approved site policy.
- **Cache writes:** GPT-6 Astra, GPT-6 Sol and GPT-6 Luna have zero separate
  cache-write surcharge. GPT-6.1 Sol and Terra, GPT-6.2 Sol and Astra, and
  GPT-6.3 Astra use the same 1.25x Standard price adjustment as uncached input,
  based on the upstream card. Standard cache writes cost $3.125 for either Sol,
  $1.5625 for GPT-6.1 Terra, and $12.50 for GPT-6.2 and GPT-6.3 Astra per
  million tokens. Apply Fast
  2.5x, Ultrafast 8x, Flex or Batch 0.5x, long context 2x and above-12hr
  retention 2x to the tiers each model supports. GPT-6.1 Sol has 20 cache-write
  fields and GPT-6.1 Terra has 16. Terra has no Ultrafast tier.
- Existing Flex / Batch discounts remain 0.5x the corresponding Standard tier
  under the site policy, where those tier fields are present. GPT-6.2 and GPT-6.3
  have no Flex fields.
- `gpt-6.1-sol`, `gpt-6.1-terra`, `gpt-6.2-sol`, `gpt-6.2-astra` and
  `gpt-6.3-astra` are complete managed replacements, so upstream syncs cannot
  restore stale or mixed-tier pricing.

## Configuration

All settings live in [`config.json`](config.json):

| Field | Description |
|---|---|
| `upstream_url` | URL to the upstream litellm pricing JSON |
| `output_file` | Output filename (default: `model_prices_and_context_window.json`) |
| `hash_file` | SHA-256 hash filename for change detection |
| `sync_mode` | `"additive"` (only add new) or `"full"` (replace each run) |
| `update_existing` | `true`: upstream is the source of truth for models it provides (see Precedence). `false`: legacy — existing entries only absorb new upstream fields, custom fields override |
| `refresh_existing_prefixes` | Prefixes whose existing entries are replaced with current upstream data on each sync, even when `update_existing` is `false` |
| `required_price_sources` | Upstream model names that must be present before syncing |
| `required_upstream_aliases` | Upstream aliases that must be present and resolve to a price card |
| `required_price_fields` | Required positive price fields by prefix; an incomplete upstream entry fails the sync |
| `legacy_fallback_file` | Historical model entries used only to fill missing models or fields |
| `prefix_filters` | List of prefixes — a model key must start with one to be included |
| `provider_sources` | List of `{"provider": "gemini/", "prefixes": ["gemini-"], "lowercase": false}` — strip the provider prefix from upstream keys and include the result if it starts with one of `prefixes` (`lowercase` lower-cases the name, e.g. `minimax/MiniMax-M3` → `minimax-m3`). `alias_of` targets are rewritten accordingly |
| `exclude_patterns` | Substring patterns to exclude (applied before prefix matching) |
| `aliases` | Map alias model keys to existing source models (deep copy pricing) |
| `custom_models` | Manually defined pricing objects (see Precedence) |
| `require_token_price_overrides` | Source models whose upstream token-price fields must all have local custom overrides |

### Adding new model prefixes

Edit the `prefix_filters` array in `config.json`:

```json
{
  "prefix_filters": [
    "claude-",
    "gpt-",
    "your-new-prefix/"
  ]
}
```

### Adding aliases

Aliases create copies of an existing model's pricing under a new key:

```json
{
  "aliases": {
    "claude-opus-4-6-thinking": {
      "source": "claude-opus-4-6",
      "description": "Thinking variant, same pricing"
    }
  }
}
```

If the source model doesn't exist in the filtered data, the alias is skipped with a warning.

## Running locally

```bash
python3 -m unittest discover -s tests -p 'test_*.py' -v
```

To rebuild from a fresh upstream snapshot:

```bash
bash rebuild.sh
```

Then prove that the generated catalog and hash are stable:

```bash
python3 scripts/sync_prices.py --config config.json --repo-root .
```

The final command must print `CHANGED=false`. No pip dependencies are required;
the script and tests use only the Python standard library.

## CRS integration

Point CRS to the raw output file from this repo:

```
MODEL_PRICES_URL=https://raw.githubusercontent.com/<owner>/model-price-repo/main/model_prices_and_context_window.json
```

The output JSON structure is identical to what litellm produces (model key -> pricing object), so CRS `pricingService.js` works without changes.

## License

[MIT](LICENSE)
