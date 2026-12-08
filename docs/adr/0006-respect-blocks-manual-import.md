# When a site blocks automation, we import files the Owner downloads

DraftKings returns 403 for its lobby and salary endpoints on the Owner's network. We decided not to work around blocks (no browser impersonation, header or cookie tricks, retry storms); the pipeline reports the block plainly and the Owner exports DKSalaries.csv from a contest and uses Import DK salaries. The same pattern applies to paywalled ownership data: use free sources or Owner-downloaded files.

## Consequences
- Imported slates get a synthetic negative draft_group_id (hash of player IDs).
