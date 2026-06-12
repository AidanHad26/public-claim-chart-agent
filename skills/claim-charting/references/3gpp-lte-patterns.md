# 3GPP LTE Claim-Charting Patterns

Use this reference when mapping LTE patent claim elements to the current example chart families.

## Labeling Attorney Charts

Use this schema shape:

```json
{
  "label_source": "attorney_claim_chart",
  "confidence_label_policy": "No high/medium/low confidence labels are assigned here. These are positive attorney-selected mappings from the source chart and should be used as expected retrieval/citation targets.",
  "expected_mappings": [
    {
      "elements": ["1.2"],
      "mapping_type": "positive",
      "attorney_confidence": "not_provided",
      "standards": ["3GPP TS 36.211"],
      "sections": [
        {
          "standard": "3GPP TS 36.211",
          "section": "6.10.1",
          "title": "Cell-specific reference signals"
        }
      ]
    }
  ]
}
```

Preserve attorney row grouping. If the chart groups `1.3` and `1.4`, label them together even if the parser split them.

## Example Family A/B: Neighboring-Cell Reference Signal Charts

Representative claim concepts:

- Radio base station or base-station method.
- First cell and second/neighbouring cell.
- Cell-specific reference signals.
- Physical structure defined by subframes, OFDM symbols, subcarriers, or resource elements.
- Resource/configuration information indicating neighbour-cell allocation.

Expected standards:

- `3GPP TS 36.211 V8.7.0`
- `3GPP TS 36.331 V8.6.0`

Important sections:

- `36.211 6.10.1 Cell-specific reference signals`
  - CRS transmitted in downlink subframes.
  - CRS transmitted on antenna ports 0 to 3.
- `36.211 6.10.1.2 Mapping to resource elements`
  - Reference signal sequence mapped to resource elements.
  - Cell-specific frequency shift based on cell ID.
  - Resource elements used for reference signal transmission.
- `36.211 4`, `4.1`, `4.2`
  - Frame structure, FDD/TDD, subframe organization.
- `36.331 4.4 Functions`
  - Broadcast of system information, neighbouring cell information, common channel configuration information.
- `36.331 5.2.1.1 System information - General`
  - MIB/SIB structure.
- `36.331 6.3.1 System information blocks`
  - SIB3 and neighbour-cell configuration references.
- `36.331 6.3.6 Other information elements - NeighCellConfig`
  - Information related to MBSFN and TDD UL/DL configuration of neighbour cells.

Retrieval hints:

- Expand `neighboring` to `neighbouring`.
- Expand `second cell` plus `resource information` to neighbour-cell configuration.
- Expand `physical structure` to resource elements, subframes, OFDM symbols, subcarriers, frame structure.
- Do not force a match if the standard only provides coarse neighbour-cell configuration but the claim requires exact CRS resource-location signalling.

## Example Family C: PDCCH / CCE / Search Space Charts

Representative claim concepts:

- UE receives control information through PDCCH.
- Control Channel Element (CCE) aggregations.
- Search spaces and PDCCH candidates.
- Start position / specific index.
- First and second modulo operations.
- Variables/constants corresponding to possible start positions.

Expected standards:

- `3GPP TS 36.201 V8.3.0`
- `3GPP TS 36.213 V8.8.0`
- Sometimes `3GPP TS 36.211` is useful for PDCCH/CCE definitions, but attorney labels here primarily cite `36.213`.

Important sections:

- `36.201 1 Scope`
  - LTE physical-layer document scope and TS 36.200 series context.
- `36.201 4 General description of LTE Layer 1`
- `36.201 4.1.1 General Protocol Architecture`
  - UE/network radio interface context.
- `36.213 9 Physical downlink control channel procedures`
- `36.213 9.1 UE procedure for determining physical downlink control channel assignment`
- `36.213 9.1.1 PDCCH Assignment Procedure`
  - UE monitors PDCCH candidates.
  - Search spaces at aggregation levels.
  - CCEs corresponding to PDCCH candidate m.
  - Table 9.1.1-1 PDCCH candidates monitored by a UE.
  - UE-specific search-space variable formula using modulo with constants.

Retrieval hints:

- Expand `modulo`, `dividend`, `divisor`, `resultant`, `specific index`, `start position` to:
  - PDCCH candidates
  - UE-specific search space
  - aggregation level
  - CCE
  - variable definition
  - RNTI / slot number / radio frame
- Formula-heavy patent language often lacks the same words as the standard, so lexical formula terms alone are insufficient.

## Evaluation Notes

Current deterministic evaluation should report:

- `recall@10`
- rank of first expected section
- found sections
- misses by label file and element group

Expected known behavior after current improvements:

- A/B CRS and neighbour-cell rows should retrieve expected sections.
- C PDCCH rows should retrieve `36.213 9.1.1`.
- A structural grouped row may miss because attorney chart maps apparatus preamble/structural terms to functional CRS/RRC passages.
