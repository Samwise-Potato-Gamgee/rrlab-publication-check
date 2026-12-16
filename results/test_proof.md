| Bug | Test that should catch it | Caught | Other tests that also failed |
| --- | --- | --- | --- |
| 1: stop after the first page | test_all_result_pages_loaded | yes | none |
| 2: remove the DOI clean-up | test_doi_variants_stored_as_one_paper | yes | test_site_numbers_filter_details_review_and_export |
| 3: remove the title clean-up | test_title_variants_match_and_different_titles_do_not | yes | test_name_rule_ignores_titles_and_checks_affiliation, test_neighbour_versions_are_linked, test_page_has_all_lab_and_extra_papers_and_k_berns_affiliation, test_sample_golden_matches_missing_and_extra, test_site_numbers_filter_details_review_and_export |
| 4: accept only the new ROR ID | test_old_and_new_ror_same_university | yes | none |
| 5: remove the year tolerance | test_sample_golden_matches_missing_and_extra | yes | none |
| 6: remove the evidence check | test_invented_evidence_becomes_unsure | yes | none |
| 7: pass on all columns | test_agent_input_has_only_allowed_fields | yes | none |
| 8: show the simple count as the full result | test_site_numbers_filter_details_review_and_export | yes | none |
| 9: count OpenAlex as an independent source | test_grades_do_not_treat_openalex_as_independent | yes | none |
| 10: do not ignore titles such as Dr. | test_name_rule_ignores_titles_and_checks_affiliation | yes | none |
| 11: leave out the lab list lookup | test_every_model_input_has_lab_list_fact | yes | none |
| 12: drop unconfirmed extras and use the old name check | test_page_has_all_lab_and_extra_papers_and_k_berns_affiliation | yes | none |
