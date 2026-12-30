# The 25 test cases of the specification

Each case of section 15 and the tests that cover it. `tests/unit/test_case_list.py` fails if a named test disappears.

| Case | What is tested | Tests |
|---|---|---|
| TC-001 | Only companies that fit the profile | `test_company_search_applies_the_customer_profile` |
| TC-002 | One company behind several addresses | `test_one_company_under_several_addresses_is_one_lead`, `test_second_run_adds_a_score_version_and_no_duplicates` |
| TC-003 | A company source is missing | `test_an_unavailable_company_source_leaves_a_gap_and_no_invented_fact` |
| TC-004 | A dated event keeps its source and date | `test_opportunity_detail_shows_score_and_sources`, `test_full_run_from_search_to_scored_opportunities` |
| TC-005 | Closed tender, event without a date | `test_a_closed_tender_is_not_an_opportunity`, `test_an_event_without_a_date_cannot_be_hot` |
| TC-006 | No approved service | `test_service_list_approval_is_for_admins_and_needs_services`, `test_invented_evidence_and_services_are_refused` |
| TC-007 | Known factors give exactly 82.0 | `test_specification_example_scores_82_and_hot`, `test_tier_boundaries` |
| TC-008 | A real address that does not support the claim | `test_full_run_from_search_to_scored_opportunities`, `test_agent_cannot_raise_a_score` |
| TC-009 | A tool or provider fails for a while | `test_provider_trouble_is_retried_then_reported`, `test_one_failed_company_does_not_stop_the_others` |
| TC-010 | Budget used up | `test_budget_stops_calls`, `test_run_out_of_tool_calls_ends_cleanly` |
| TC-011 | A page gives orders | `test_malicious_page_is_returned_as_plain_data`, `test_tool_outside_the_agents_list_is_refused_and_audited` |
| TC-012 | Export without approval or after an edit | `test_a_draft_is_approved_and_exported_once`, `test_an_edit_ends_the_approval` |
| TC-013 | The same watched event again | `test_a_watched_company_shows_each_event_once`, `test_a_new_event_is_saved_checked_and_found_only_once` |
| TC-014 | Too little feedback | `test_too_little_feedback_changes_nothing` |
| TC-015 | A whole sample run | `test_full_run_from_search_to_scored_opportunities`, `test_progress_is_replayed_in_order` |
| TC-016 | Another organisation's records, search and live progress | `test_another_organisation_sees_nothing`, `test_another_organisation_finds_nothing`, `test_one_tenant_cannot_read_change_or_write_for_another` |
| TC-017 | Bad JSON and unknown fields | `test_a_bad_answer_is_repaired_twice_at_most`, `test_every_agent_contract_refuses_unknown_and_missing_fields` |
| TC-018 | Equal requests at the same moment | `test_equal_requests_at_the_same_moment_start_one_run` |
| TC-019 | A worker stops in the middle | `test_run_continues_after_a_worker_stops`, `test_a_worker_that_lost_its_job_cannot_write` |
| TC-020 | Cancel a running run | `test_cancel_stops_new_steps_and_keeps_finished_work` |
| TC-021 | Redirects and private addresses | `test_unsafe_address_is_refused`, `test_allowed_name_with_a_private_address_is_refused` |
| TC-022 | A document is withdrawn | `test_withdrawn_document_disappears_at_once_and_its_evidence_is_revoked`, `test_an_opportunity_is_flagged_when_a_source_is_withdrawn` |
| TC-023 | No contact, few known factors | `test_unknown_counts_as_zero_and_is_not_rescaled`, `test_low_coverage_needs_research` |
| TC-024 | Live progress reconnects | `test_progress_is_replayed_in_order`, `frontend/tests/unit/stream.test.ts`, `frontend/tests/e2e/app.spec.ts` |
| TC-025 | Sample mode stays apart from live mode | `test_a_sample_run_opens_no_connection_to_the_internet`, `test_live_run_is_refused_on_a_fixture_server` |

TC-021: live web sources are not built, so the address rules are tested on their own and not through a real redirect.
