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
4. Auto-fills configured cache prices and applies custom model definitions
5. Replaces complete entries listed in `price_overrides.json`
6. Builds aliases from the final custom or managed source entries
7. Writes the output JSON + SHA-256 hash, committing only if content changed

The transformation order is deliberately fixed:

```text
fetch/filter/provider sources/merge -> cache auto-fill -> custom models -> managed whole-entry replacement -> aliases -> JSON/SHA-256
```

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

Aliases are generated after managed replacements. In particular,
`codex-auto-review` always copies the final managed `gpt-5.6-luna` entry.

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

The five GPT-6 / GPT-6.1 managed cards use the Standard token credit ratios in
[ChatGPT pricing](https://learn.chatgpt.com/docs/pricing), applied separately to
the unchanged `gpt-5.6-sol` catalog rates: $5 input, $0.50 cached input and $30
output per million tokens. These are site-specific billing prices, not official
OpenAI API USD prices or a uniform credits-to-USD conversion.

| Model | Input / 1M | Cached input / 1M | Output / 1M |
| --- | ---: | ---: | ---: |
| `gpt-6-astra` | $12.50 | $1.25 | $75 |
| `gpt-6.1-sol` | $2.50 | $0.125 | $15 |
| `gpt-6.1-terra` | $1.25 | $0.0625 | $7.50 |
| `gpt-6-sol` | $2.50 | $0.25 | $15 |
| `gpt-6-luna` | $0.125 | $0.0125 | $0.75 |

- **Fast:** `_priority` prices are **2.5x** the corresponding Standard prices,
  following included subscription usage. Do not substitute the purchased-credit
  / Enterprise pay-as-you-go multiplier of 2x.
- **Ultrafast:** `_ultrafast` prices are **8x** Standard for `gpt-6-astra` and
  `gpt-6.1-sol`, where supported, following included subscription usage. The
  purchased-credit multiplier is 6x. See [Speed](https://learn.chatgpt.com/docs/agent-configuration/speed).
- **Long context:** retain the existing site policy above 272,000 input tokens.
  `gpt-6-sol`, `gpt-6.1-sol`, `gpt-6.1-terra` and `gpt-6-luna` use 2x input / cached-input prices
  and 1.5x output prices. Astra has no long-context surcharge. Apply the speed
  multiplier to the matching long-context prices as well. The cited ChatGPT
  pricing page does **not** specify a separate long-context credit rate; these
  multipliers are retained site policy, not a newly verified official credit rule.
- **Cache writes:** GPT-6 Astra, GPT-6 Sol and GPT-6 Luna have zero separate
  cache-write surcharge. GPT-6.1 Sol and Terra scale upstream cache writes by the
  input-price adjustment of 1.25x. Standard prices per million tokens are
  $3.125 for Sol and $1.5625 for Terra.
  Apply Fast 2.5x, Ultrafast 8x for Sol, Flex or Batch 0.5x, long context 2x
  and above-12hr retention 2x where supported.
- Existing Flex / Batch discounts remain 0.5x the corresponding Standard tier
  as a site policy; the credit page does not establish those discounts.
- `gpt-6.1-sol` and `gpt-6.1-terra` are complete managed replacements, so additive upstream syncs
  cannot restore stale or mixed-tier pricing.

## Configuration

All settings live in [`config.json`](config.json):

| Field | Description |
|---|---|
| `upstream_url` | URL to the upstream litellm pricing JSON |
| `output_file` | Output filename (default: `model_prices_and_context_window.json`) |
| `hash_file` | SHA-256 hash filename for change detection |
| `sync_mode` | `"additive"` (only add new) or `"full"` (replace each run) |
| `update_existing` | `true`: upstream is the source of truth for models it provides (see Precedence). `false`: legacy — existing entries only absorb new upstream fields, custom fields override |
| `prefix_filters` | List of prefixes — a model key must start with one to be included |
| `provider_sources` | List of `{"provider": "gemini/", "prefixes": ["gemini-"], "lowercase": false}` — strip the provider prefix from upstream keys and include the result if it starts with one of `prefixes` (`lowercase` lower-cases the name, e.g. `minimax/MiniMax-M3` → `minimax-m3`). `alias_of` targets are rewritten accordingly |
| `exclude_patterns` | Substring patterns to exclude (applied before prefix matching) |
| `aliases` | Map alias model keys to existing source models (deep copy pricing) |
| `custom_models` | Manually defined pricing objects (see Precedence) |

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
