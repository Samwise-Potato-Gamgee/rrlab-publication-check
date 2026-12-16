# RRLab publication check

How complete and correct is the OpenAlex data for one robotics lab? I compared it with the publication list of my own lab, the Robotics Research Lab at RPTU Kaiserslautern-Landau (papers by Prof. Karsten Berns, 2023-2025).

**[Open the report](https://samwise-potato-gamgee.github.io/rrlab-publication-check/)**

This is a personal student project with public data. It is not an official page of RRLab or RPTU.

## Result

| | Simple import | With all rules |
|---|---|---|
| Lab papers found in OpenAlex (of 51) | 24 | 44 |
| Missing | 27 | 7 |

The rules were written on 2023 and 2024. On 2025, which was run afterwards, the number went from 3 to 9 of 10.

## What I found

- **Some missing papers are not really missing.** 4 of the 7 are in OpenAlex, but hidden from the normal search, merged into another version, or his name is not linked to his author record.
- **The lab page is not complete either.** OpenAlex has 24 more papers. The publisher data names him as an author on all of them. 2 are other versions of papers on the lab list.
- **"Wrong" years are mostly not wrong.** In 11 of 12 cases the lab uses a different date than OpenAlex, for example the conference year instead of the publication year.
- **Two first authors seem to be linked to the wrong person.** On one paper the publisher names Zhijing Lu, but the linked OpenAlex record is Zhou Lü.

## How it works

1. Download the papers from OpenAlex and the publisher data from Crossref. The raw answers are saved, so the comparison and the report run offline.
2. Compare them with the lab list in SQLite, with rules for titles, years, author records and the old and new university ID.
3. Give every paper a grade. The lab page and the publisher data count as independent sources. OpenAlex does not, because it takes much of its data from Crossref.
4. An AI agent investigates the open cases. It has to name the facts behind each answer. The code checks that these facts exist and are the right kind for the answer. If not, the case goes to a person.

## Can the agent be trusted?

43 real cases and 20 trap cases with known answers, for example papers by other people named Berns or years that were changed on purpose.

| | Right | Wrong | Passed to a person |
|---|---|---|---|
| Qwen3 8B, first version | 25 | 6 | 32 |
| Qwen3 8B, second version | 42 | 16 | 5 |
| DeepSeek Flash, second version | 59 | 1 | 3 |
| Always the most common answer for each problem type | 35 | 28 | 0 |

In the first version the agent often judged without opening the lab list. The evidence check stopped those answers. In the second version the code does all lookups and the model only judges. The second runs came after I knew the first result, so they are not a blind test. On the real cases alone, the lead over the simple guess is small (39 against 35).

Qwen runs locally and sends nothing out. DeepSeek only received public paper data and cost about 0.07 USD for all cases.

## Do the tests work?

For every test there is a deliberate bug. `scripts/prove_tests.py` puts the bug into a copy of the code and checks that the test fails. All 12 bugs are caught. The list is in [results/test_proof.md](results/test_proof.md).

## What went wrong on the way

- My first "before" number was 0 of 51, only because the lab page ends every title with a full stop. That made the improvement look much bigger than it is, so I replaced it.
- One paper disappeared from the report because the publisher writes "K. Berns". The paper count gave it away: 74 instead of 75. Now a test checks that no paper can get lost.

All changes are in the audit record of the report.

## Run it

Python 3.14 is needed.

```bash
python3.14 -m venv envs
./envs/bin/python -m pip install -r requirements.txt
./envs/bin/python -m playwright install chromium
```

Create `.env` with `OPENALEX_API_KEY` and optionally `DEEPSEEK_API_KEY`.

```bash
./envs/bin/python -m rrlab_check all
./envs/bin/python -m rrlab_check agent
./envs/bin/python -m rrlab_check site
./envs/bin/python -m pytest -q
./envs/bin/python scripts/prove_tests.py
```

`all` works without a key using the saved raw answers; only `fetch --refresh` downloads again and needs `OPENALEX_API_KEY`. `agent` uses the local Qwen model through Ollama without a key and skips DeepSeek when `DEEPSEEK_API_KEY` is missing. `site`, pytest and `prove_tests.py` work without a key.

## Limits

One professor, 51 papers, small numbers. Single cases can change the result.

## How this was made

I chose the question and the scope and checked the 51 lab papers row by row against the lab page. I also checked all 43 reference answers myself. Each one is in [data/reference_verdicts.csv](data/reference_verdicts.csv) with its reason and source. An AI coding agent helped me with the code.
