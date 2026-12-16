# Agent report (practice)

## Counts

| Group | N | Right | Wrong | Unsure (human) | Simple right | Simple not right |
|---|---:|---:|---:|---:|---:|---:|
| All cases | 16 | 13 | 2 | 1 | 8 | 8 |
| Practice cases | 16 | 13 | 2 | 1 | 8 | 8 |
| extra | 4 | 3 | 0 | 1 | 2 | 2 |
| missing | 2 | 2 | 0 | 0 | 2 | 0 |
| wrong_year | 10 | 8 | 2 | 0 | 4 | 6 |

Simple comparison: always give the most common correct answer for that problem.

## Checks

- Answers not passed on (not unsure): right 13 of 15.
- Evidence check stopped an answer: 1 times.
- Comparison: The agent is better than the simple comparison.

## Wrong answers

| Title | Agent answer | Correct answer | Agent reason |
|---|---|---|---|
| Simulated Pedestrian Modelling for Reliable Testing of Autonomous Vehicle in Pedestrian Zones | openalex_right | both_ok | Crossref and OpenAlex date facts consistently support 2021, while the lab_year of 2020 lacks supporting evidence. |
| Behavior-Based Obstacle Detection in Off-Road Environments Considering Data Quality | openalex_right | both_ok | Crossref issued year (2019) and online year (2019) align with OpenAlex's 2019 publication date, while the lab's 2017 year corresponds to a conference year, not the actual publication date. |

## Timing

- Total: 281.8 s; mean per case: 17.61 s; median: 12.58 s; min/max: 7.81/62.20 s.
- Per-case times are in the agent answers CSV.
