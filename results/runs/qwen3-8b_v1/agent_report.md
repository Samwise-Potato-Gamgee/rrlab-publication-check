# Agent report (main)

## Counts

| Group | N | Right | Wrong | Unsure (human) | Simple right | Simple not right |
|---|---:|---:|---:|---:|---:|---:|
| All cases | 63 | 25 | 6 | 32 | 35 | 28 |
| Real cases | 43 | 12 | 6 | 25 | 35 | 8 |
| Trap cases | 20 | 13 | 0 | 7 | 0 | 20 |
| extra | 36 | 6 | 1 | 29 | 22 | 14 |
| missing | 7 | 3 | 2 | 2 | 2 | 5 |
| wrong_year | 20 | 16 | 3 | 1 | 11 | 9 |

Simple comparison: always give the most common correct answer for that problem.

## Checks

- Answers not passed on (not unsure): right 25 of 31.
- Evidence check stopped an answer: 28 times.
- Comparison: The agent is no better than the simple comparison.

## Wrong answers

| Title | Agent answer | Correct answer | Agent reason |
|---|---|---|---|
| Nachhaltige Landwirtschaft mittels Künstlicher Intelligenz – Ein plattformbasierter Ansatz für Forschung und Industrie. | outside_default_search | name_not_linked | The paper exists in OpenAlex but is not listed in Crossref, suggesting it's only available in extended data. |
| Multi-year monitoring of wheat phenology and effect of climate change in the south Asian region using Sentinel-2 NDVI time series analysis | wrong_author | real | Karsten Berns is listed as an author in Crossref but with no affiliation, while the lab list expects an affiliation with RRLab/Kaiserslautern. |
| On Demand Ride Sharing: Scheduling of an Autonoumous Bus Fleet for Last Mile Travel | lab_right | both_ok | Crossref indicates the conference year was 2022 (C8), supporting the lab's record, while OpenAlex's 2023 aligns with published dates but doesn't contradict the lab's conference year. |
| Preliminary analysis of RGB-NIR Image registration techniques for off-road forestry environments. | openalex_right | both_ok | The OpenAlex record confirms the publication date as 2026-03-12, directly contradicting the lab's 2025 year. Crossref lacks this DOI, so OpenAlex's date is the authoritative source. |
| Intralogistics application with a fleet of robots on a private 5G campus network. | other_version | name_not_linked | The lab list entry [L1] matches the title and year but does not list Karsten Berns as an author, while OpenAlex [O6] confirms he is an author. This suggests the lab list has a different version of the work. |
| Multimodal Perceptual Cues for Context-Aware Human-Robot Interaction | lab_right | both_ok | Crossref conference year 2022 supports the lab's stated year, while OpenAlex year 2023 is not corroborated by Crossref's issued/print/online dates. |

## Timing

- Total: 2241.7 s; mean per case: 35.58 s; median: 33.27 s; min/max: 13.87/85.71 s.
- Per-case times are in the agent answers CSV.
