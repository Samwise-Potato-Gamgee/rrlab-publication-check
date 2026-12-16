# Agent report (main)

## Counts

| Group | N | Right | Wrong | Unsure (human) | Simple right | Simple not right |
|---|---:|---:|---:|---:|---:|---:|
| All cases | 63 | 42 | 16 | 5 | 35 | 28 |
| Real cases | 43 | 26 | 14 | 3 | 35 | 8 |
| Trap cases | 20 | 16 | 2 | 2 | 0 | 20 |
| extra | 36 | 31 | 1 | 4 | 22 | 14 |
| missing | 7 | 3 | 3 | 1 | 2 | 5 |
| wrong_year | 20 | 8 | 12 | 0 | 11 | 9 |

Simple comparison: always give the most common correct answer for that problem.

## Checks

- Answers not passed on (not unsure): right 42 of 58.
- Evidence check stopped an answer: 5 times.
- Comparison: The agent is better than the simple comparison.

## Wrong answers

| Title | Agent answer | Correct answer | Agent reason |
|---|---|---|---|
| Pose Estimation of an Autonomous Drilling Excavator. | openalex_right | both_ok | Crossref and OpenAlex both confirm 2025 as the publication year, while the lab list cites 2024 as the conference year. |
| Bio-Inspired Imprecise Impedance Control of Muscle-Driven Robotic Limbs. | openalex_right | both_ok | Crossref online year (2022) and OpenAlex year (2022-08-25) directly support 2022, while lab_year (2023) lacks corroborating date facts. |
| Transferring off-road control concepts to watercraft used in flooded areas. | lab_right | both_ok | Crossref conference year and OpenAlex year both indicate 2022, conflicting with the lab's 2023 claim. |
| From Single-Task Autonomy to Swappable Implements: Architecture Evolution on the Unimog U5023 | real | other_version | OpenAlex author list includes Karsten Berns, and the lab list has a matching entry for the same paper. |
| Pose Estimation of an Autonomous Drilling Excavator. | other_version | outside_default_search | The lab list entry [L1] matches the title and authors but lists the year as 2024, while OpenAlex and Crossref [O2][C5] indicate the published year is 2025. This suggests the lab list has a conference version (2024) and OpenAlex has the final published version (2025). |
| Autonomous Shuttle for Pedestrian Zones. | openalex_right | both_ok | Crossref issued year (C4) and OpenAlex year (O2) both confirm 2024, conflicting with lab_year 2023. The lab list's 2023 likely refers to conference presentation, not publication date. |
| Reverse-Engineering of Behavior-Based Robot Components. | openalex_right | both_ok | Crossref and OpenAlex consistently list 2024 as the publication year, while the lab list cites 2023 as the conference year for the same work. |
| On Demand Ride Sharing: Scheduling of an Autonoumous Bus Fleet for Last Mile Travel | openalex_right | both_ok | Crossref and OpenAlex both confirm 2023 as the publication year, while the lab list cites 2022 likely referring to a conference presentation date rather than the formal publication. |
| Traction Optimization for Robust Navigation in Unstructured Environments Using Deep Neural Networks on the Example of the Off-Road Truck Unimog | openalex_right | both_ok | Crossref and OpenAlex data consistently indicate 2023 as the publication year, while the lab list cites 2022. The conference year in Crossref (2022) likely refers to the conference date, not the publication date. |
| Chit-Chat with Humanoid. LLMs for University Icebreaker Session. | openalex_right | both_ok | Crossref and OpenAlex facts consistently support 2025, while the lab list's 2024 is not corroborated by any date facts. |
| Ontologies for Autonomous Agricultural Robots and Implements. | lab_right | openalex_right | Crossref and OpenAlex data confirm 2025 as the publication year, conflicting with the lab's 2026 claim. |
| Preliminary analysis of RGB-NIR Image registration techniques for off-road forestry environments. | openalex_right | both_ok | OpenAlex provides a specific publication date of 2026-03-12, while the lab list's 2025 year lacks supporting date facts. No Crossref date fact confirms the lab's year. |
| Intralogistics application with a fleet of robots on a private 5G campus network. | not_his | name_not_linked | The lab list entry matches the title and authors, but the OpenAlex record shows Berns, Karsten with no affiliation, conflicting with RRLab's association. |
| Evaluating the Robustness of Off-Road Autonomous Driving Segmentation against Adversarial Attacks. A Dataset-Centric analysis. | not_there | other_version | The lab list confirms the paper exists, but OpenAlex search results lack a matching entry. |
| Multimodal Perceptual Cues for Context-Aware Human-Robot Interaction | openalex_right | both_ok | Crossref online year (2023) and OpenAlex publication date (2023-04-14) align, supporting OpenAlex's year. Lab list's 2022 likely refers to a conference version, not the published year. |
| Global map generation using local feature grid maps for autonomous vehicles in frequently changing off-road environments. | openalex_right | both_ok | Crossref and OpenAlex both indicate 2024 as the publication year, while the lab list cites 2023 for a conference presentation. The actual published version (book chapter) was released in 2024. |

## Timing

- Total: 1074.7 s; mean per case: 17.06 s; median: 11.78 s; min/max: 6.81/77.38 s.
- Per-case times are in the agent answers CSV.
