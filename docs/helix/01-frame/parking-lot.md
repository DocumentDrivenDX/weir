---
ddx:
  id: parking-lot
  authoring:
    home: repo
  links: [prd]
---
# Parking Lot

Deferred items. Each needs a decision to enter scope.

| Item | Why parked | Entry condition |
|------|------------|-----------------|
| Idle-compute check (warehouses without short auto-stop, apps running for hours, frequent job schedules, endpoints that never scale to zero) | Reads provisioning APIs, so it needs resource-read identities and a different trust model than billing reads | A real miss that billing-based anomaly detection could not catch within days |
| Budgets and automated actions (stop, scale down) | Weir reads, it does not change provider state | Operator asks, with a stated safety model |
| Creating or enforcing Databricks compute policies, serverless usage policies and budgets | They are preventive controls in the platform; Weir reports tag coverage and gaps but does not change provider state | An operator asks, with a stated safety model |
| An export job inside the operator's Databricks that writes usage tables to storage for Weir to read | Needs something deployed in the operator's workspace, outside Weir | The daily warehouse query proves too costly or too slow |
| Enabling billing exports (Azure FOCUS export, Google Cloud BigQuery export) | Weir reads and does not change provider state; it documents the setup instead | An operator asks, with a stated safety model |
| Dashboard or hosted UI | Command line and files are enough at first | Reports prove insufficient for the first clients |
| What-if cost modelling of alternative architectures | Analysis, not consolidation | Weir has real records to model from |
| Chargeback-grade invoicing | Showback with reconciliation first | A client contract requires it |
| Additional sources: AWS, GitHub Copilot, other agents, other SaaS | Five providers plus erg first | A connector request with a usable billing source |
