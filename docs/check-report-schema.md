# Detailed Check Report Schema (`v1`)

`mempr check --json FILE` writes the dictionary returned by `Review.to_dict()` in
[`src/mempr/check.py`](../src/mempr/check.py) as UTF-8 JSON. The versioned JSON
Schema (Draft 2020-12) for this payload lives at
[`schemas/check-report-v1.schema.json`](../schemas/check-report-v1.schema.json).

> **Scope note:** This schema covers the detailed report emitted by
> `mempr check --json FILE` (and `Review.to_dict()`). It does **not** cover the
> counts-only stdout payload emitted by `mempr check --summary`
> (`blocked`, `problems`, `warnings`, `added`, `removed`).

## Required top-level fields

`Review.to_dict()` always emits all 12 top-level keys. Lists are empty (`[]`) when
no items of that kind occurred.

| Field | Type | Meaning |
| --- | --- | --- |
| `base` | `string` | Resolved base revision (typically a Git commit SHA from `git rev-parse`, or a label from `review_vaults`). |
| `head` | `string` | Resolved head revision (typically a Git commit SHA, or a label from `review_vaults`). |
| `merge_base` | `string` | Common ancestor revision (typically a Git commit SHA from `git merge-base`, or the base label from `review_vaults`). |
| `blocked` | `boolean` | **Review verdict.** `true` when `problems > 0`, `false` otherwise. Warnings alone do not set `blocked` to `true`. |
| `problems` | `integer` (`>= 0`) | Total blocking problem count: `len(git_conflicts) + len(property_conflicts) + len(file_issues) + (1 if dropped else 0) + len(blocking findings)`. |
| `added` | `array<Triple>` | Graph triples present in the head graph that were absent in the common ancestor. |
| `removed` | `array<Triple>` | Graph triples present in the common ancestor that are absent in the head graph. |
| `git_conflicts` | `array<string>` | Repository-relative paths that Git could not merge cleanly. |
| `property_conflicts` | `array<PropertyConflict>` | Properties modified to different values on both `base` and `head` since `merge_base`. |
| `dropped` | `array<Triple>` | Graph triples expected in the three-way graph merge that disappeared after Git's text merge. |
| `file_issues` | `array<FileIssue>` | Newly introduced Markdown/YAML lint issues detected in the vault. |
| `findings` | `array<Finding>` | Newly introduced Cypher review rule findings (`block` and `warn`). |

## Nested structures

### Graph triples (`added`, `removed`, `dropped`)

Each triple is serialized as a tagged array of strings with a fixed arity:

- **Node** (2 items): `["node", node_id]`
  Example: `["node", "Fact/payments-api--database--postgres-15"]`
- **Property** (4 items): `["prop", node_id, key, json_value]`
  `json_value` is a JSON-encoded string (for example `"\"postgres-15\""` or `"true"`); parse it with `json.loads(...)` if you need the typed value.
- **Relationship** (5 items): `["rel", src_id, rel_type, dst_id, json_props]`
  `json_props` is a JSON-encoded object string (typically `"{}"`).

### `property_conflicts[]`

Each entry has four required string keys:

- `node`: node identifier (for example `"Fact/payments-api--database--postgres-15"`)
- `key`: conflicting property key
- `base_value`: JSON-encoded property value on the base branch
- `head_value`: JSON-encoded property value on the head branch

### `file_issues[]`

Each entry has three required string keys:

- `kind`: one of `"duplicate_key"`, `"bad_frontmatter"`, `"conflict_marker"`, `"name_mismatch"`
- `path`: vault-relative POSIX path to the broken note
- `detail`: human-readable explanation

### `findings[]`

Each entry has five required keys:

- `rule` (`string`): rule identifier (built-in or custom from `memory-rules.yaml`)
- `severity` (`"block" | "warn"`): `"block"` increments `problems` and sets `blocked: true`; `"warn"` is informational
- `text` (`string`): rule message template formatted with `row`
- `cypher` (`string`): trimmed Cypher query for the rule
- `row` (`object`): raw Cypher result row

## Optional fields, arbitrary rule columns, and forward compatibility

- **No optional standard keys in v1:** every key listed in the tables above is always emitted and marked `required` in the schema.
- **Arbitrary `findings[].row` columns:** `row` is typed as an open JSON object (`"additionalProperties": true`). Different built-in rules and user-defined rules in `memory-rules.yaml` return arbitrary column names and JSON value types (strings, integers such as `hops`, booleans, `null`, arrays, or nested objects).
- **Forward-compatible object evolution:** the root report object and every nested object (`propertyConflict`, `fileIssue`, `finding`) set `"additionalProperties": true`. Future minor releases may add new keys without breaking v1 validation; consumers should tolerate unknown keys.
- **Breaking changes:** removing or renaming a required key, or narrowing an existing field's type or semantics, will be published under a new versioned filename in `schemas/` (for example `schemas/check-report-v2.schema.json`).

## Local validation example (synthetic data)

Validation libraries are kept in development dependencies only (`pip install -e ".[dev]"`).
To generate a report from a local Git checkout:

```sh
mempr check --base origin/main --head HEAD --json review.json
```

To validate a synthetic or generated report locally with Python and `jsonschema`:

```python
import json
from pathlib import Path
from jsonschema import Draft202012Validator

schema = json.loads(Path("schemas/check-report-v1.schema.json").read_text("utf-8"))
validator = Draft202012Validator(schema)

synthetic_report = {
    "base": "1111111111111111111111111111111111111111",
    "head": "2222222222222222222222222222222222222222",
    "merge_base": "1111111111111111111111111111111111111111",
    "blocked": True,
    "problems": 1,
    "added": [
        ["node", "Fact/sample-svc--queue--kafka"],
        ["prop", "Fact/sample-svc--queue--kafka", "value", '"kafka"'],
        ["rel", "Fact/sample-svc--queue--kafka", "ABOUT", "Entity/sample-svc", "{}"],
    ],
    "removed": [],
    "git_conflicts": [],
    "property_conflicts": [],
    "dropped": [],
    "file_issues": [],
    "findings": [
        {
            "rule": "contradiction",
            "severity": "block",
            "text": "`sample-svc` has two active values for `queue`: `kafka` and `rabbitmq`.",
            "cypher": "MATCH (a:Fact)-[:ABOUT]->(e:Entity)<-[:ABOUT]-(b:Fact) RETURN a.name AS fact",
            "row": {
                "fact": "sample-svc--queue--kafka",
                "other": "sample-svc--queue--rabbitmq",
                "entity": "sample-svc",
                "predicate": "queue",
                "value": "kafka",
                "other_value": "rabbitmq",
                "hops": 1,
            },
        }
    ],
}

validator.validate(synthetic_report)
print("Report is valid; blocked =", synthetic_report["blocked"])
```

If you need to validate a file produced by `mempr check --json review.json`, replace
`synthetic_report` with `json.loads(Path("review.json").read_text("utf-8"))`. Check
the CLI exit code (`0` passed, `1` blocked, `2` setup/usage error) before reading the
JSON file.
