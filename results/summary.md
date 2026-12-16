# RRLab OpenAlex check summary

### 2023-2024

| Metric | simple | full |
|---|---:|---:|
| lab papers | 41 | 41 |
| papers found | 21 | 35 |
| papers missing | 20 | 6 |
| extra papers | 21 | 11 |
| of the found papers: wrong year | 3 | 6 |
| of the found papers: wrong university | 1 | 1 |
| duplicates | 0 | 0 |
| missing papers with a doubtful candidate | 12 | 0 |
| filed under a neighbouring year | 3 | 3 |
| old ROR only (not a mistake) | 11 | 11 |
| not a paper (not a mistake) | 0 | 0 |

### 2025

| Metric | simple | full |
|---|---:|---:|
| lab papers | 10 | 10 |
| papers found | 3 | 9 |
| papers missing | 7 | 1 |
| extra papers | 15 | 13 |
| of the found papers: wrong year | 0 | 1 |
| of the found papers: wrong university | 0 | 2 |
| duplicates | 0 | 0 |
| missing papers with a doubtful candidate | 5 | 0 |
| filed under a neighbouring year | 0 | 1 |
| old ROR only (not a mistake) | 4 | 5 |
| not a paper (not a mistake) | 0 | 0 |

### Missing reasons in full

| Reason | 2023-2024 | 2025 |
|---|---:|---:|
| not in OpenAlex | 1 | 1 |
| outside default search | 1 | 0 |
| name not linked | 2 | 0 |
| other author | 1 | 0 |
| split record | 0 | 0 |
| merged with another version | 1 | 0 |

### Single rule switched off in full

| Rule off | 2023-2024 change | 2025 change |
|---|---|---|
| all_author_records | papers found: 35 to 33; wrong university: 1 to 0 | papers found: 9 to 8; extra papers: 13 to 10; wrong university: 2 to 1 |
| clean_doi | no change | no change |
| clean_title | papers found: 35 to 27; extra papers: 11 to 19 | papers found: 9 to 4; extra papers: 13 to 18; wrong university: 2 to 1 |
| year_tolerance | papers found: 35 to 32; extra papers: 11 to 12 | papers found: 9 to 8; wrong university: 2 to 1 |
| same_university | wrong university: 1 to 5 | no change |
| group_versions | no change | no change |

### Changes after the first 2025 run

- The simple rule set now removes only a leading https://doi.org/ DOI prefix, lower-cases titles, trims outer spaces and one final full stop, uses only the largest author record, requires the same year, accepts only the new ROR ID and does not group versions; first-author checking is unchanged.
- Counting now reports lab papers, papers found, papers missing, extra papers, wrong year and wrong university among found papers, duplicates, and separate lines for doubtful candidates and papers filed under a neighbouring year. total_mistakes is removed, and works found only by the second lookup stay missing and are not counted under found-paper wrong year.
- group_versions now explicitly links other DOI versions of lab_list_neighbours.csv works as versions rather than extras.
- Missing other-author cases are split into outside default search, name not linked and other author.
- Crossref years from a title search are shown only when the cleaned title is the same and the first author matches.

### Concrete findings

- The golden row 'Exploring LLM-Powered Multi-Session Human-Robot Interactions with University Students.' (2025) has DOI `10.3389/frobt.2025.1585589` while OpenAlex stores `https://doi.org/10.3389/frobt.2025.1585589`; clean_doi matches them by the same DOI.
- The golden row '“Thanks for the Practice!”. LLM-Powered Social Robot as Tandem Language Partner at University.' matches OpenAlex title '“Thanks for the Practice!”: LLM-Powered Social Robot as Tandem Language Partner at University'; both have the same cleaned title.
- The golden row 'Preliminary analysis of RGB-NIR Image registration techniques for off-road forestry environments.' is listed under 2025, while the matched OpenAlex work has year 2026 (Crossref years: not in Crossref).
- The golden row 'Pose Estimation of an Autonomous Drilling Excavator.' (2024) is found in OpenAlex via a second lookup, not under his kept author records.
- With all_author_records off, the golden row 'Preliminary analysis of RGB-NIR Image registration techniques for off-road forestry environments.' (2025) is reported as missing_split_record because it only appears under a smaller author record.
