## New requirements discussed for the capstone

### A. Interactive Policy Lab

**This will be the signature feature of RiskStream.**

The reviewer can experiment with different fraud prevention policies using historical transactions and existing model scores.

#### Interactive controls

- Review probability threshold
- Decline probability threshold
- Available analyst capacity
- Manual review cost
- False decline cost
- Fraud loss assumptions
- Analyst fraud detection efficiency
- Transaction replay period

#### Dynamically calculated results

- Fraud cases detected
- Fraud cases missed
- Legitimate transactions declined
- Transactions sent for manual review
- Analyst capacity utilization
- Estimated financial loss
- Estimated cost savings
- Transactions whose decisions changed

We already have an excellent real experiment in the project.

|Metric|Original policy|Headroom policy|
|---|--:|--:|
|Review capacity|3%|3%|
|Actual review rate|3.73%|2.79%|
|Fraud flagged|63.0%|60.8%|
|Estimated cost reduction|50.0%|46.0%|
|Queue status|🔴 Overloaded|🟢 Within capacity|

The frontend will allow reviewers to experience this trade-off themselves.

The underlying cost optimization and threshold calculations already exist. The interactive simulation engine and frontend integration remain to be developed.

### B. Transaction Replay Desk

A visual representation of transactions flowing through RiskStream.

- Play, pause and resume transaction replay.
- Change replay speed.
- Inspect incoming payments.
- View live fraud probability.
- Display APPROVE, REVIEW and DECLINE decisions.
- Filter transactions by risk and decision.
- Inspect individual transactions.
- Observe changing transaction statistics.

Two distinct modes will be available in the proposed design.

|Mode|Purpose|
|---|---|
|PaySim live replay|Demonstrate the actual streaming, API, PostgreSQL and Redis architecture|
|IEEE-CIS offline replay|Demonstrate realistic fraud detection challenges and policy simulation|

### C. Individual payment investigation

Clicking a transaction should open a detailed investigation panel.

For example, using illustrative values:

```
Transaction ID       TXN-102847
Transaction Amount   ₹45,000
Fraud Probability    38.7%
Risk Level           HIGH
Decision             REVIEW
Model                LightGBM
Feature Source       Redis
Inference Time       4.2 ms
```

The panel should include:

- Transaction details.
- Fraud probability visualization.
- Decision threshold visualization.
- Model and policy versions.
- Feature information.
- Decision history.
- Alternative policy decisions.
- Delayed outcome history.

**Explainable AI using SHAP** could also be added as an extension, allowing reviewers to understand which features contributed most to an individual prediction.

### D. Delayed fraud outcome simulator

This is another particularly interesting feature because the backend functionality already exists.

The reviewer can advance a simulated clock and observe how the system learns about fraud over time.

```
Day 1     Payment approved
   ↓
Day 3     Outcome unknown
   ↓
Day 8     Customer disputes payment
   ↓
Day 10    Fraud confirmed in simulation
   ↓
Day 31    Payment eligible for matured performance reporting
```

The frontend should demonstrate:

- Pending fraud outcomes.
- Simulated chargebacks.
- Analyst-confirmed fraud.
- Matured and unmatured transactions.
- Observed performance.
- Dataset ground truth.
- Selection bias.

Your existing experiment already demonstrates a significant finding.

|Metric|Observed labels|Dataset truth|
|---|--:|--:|
|Review precision|25.4%|25.4%|
|Review recall|31.1%|16.6%|
|Expected cost per payment|2.590|2.905|

This helps explain why evaluating a deployed fraud model can be difficult when outcomes arrive late or remain unobserved.

### E. Model Release Center

A dedicated frontend for model lifecycle management.

It should display:

- Current champion model.
- Challenger model.
- Training history.
- Model performance comparison.
- Calibration comparison.
- Financial cost comparison.
- Review capacity comparison.
- Promotion eligibility.
- Approval and rejection history.

Your existing challenger provides an excellent real demonstration.

|Metric|Champion|Challenger|
|---|--:|--:|
|PR-AUC|0.5534|0.5513|
|ROC-AUC|0.9092|0.9076|
|Estimated policy cost|285,780|292,012|
|Review rate|2.83%|2.93%|

#### Promotion evaluation

|Promotion gate|Result|
|---|---|
|Cost improvement|❌ Failed|
|Statistical significance of cost improvement|❌ Failed|
|Review capacity|✅ Passed|
|Calibration|✅ Passed|
|Model ranking|✅ Passed|
|Feature compatibility|✅ Passed|

**Final decision — Challenger rejected. Existing champion retained.**

This demonstrates automated model governance and evidence-based model replacement.

### F. Model drift monitoring

A dedicated visualization of how the model's operating environment changes over time.

- Feature distribution changes.
- Fraud probability distribution changes.
- PSI and KS statistics.
- Weekly fraud rate.
- Drifted feature rankings.
- Model calibration.
- Review queue changes.
- Drift alerts.
- Historical performance trends.

The existing backend already supports these calculations, including the injected drift experiment.

### G. Safe model deployment

This remains part of the original Phase 8.

- Shadow deployment.
- Champion and challenger parallel scoring.
- Prediction disagreement analysis.
- Canary deployment.
- Traffic allocation.
- Automated guardrails.
- Manual and automatic rollback.
- Deployment history.

The frontend can eventually visualize the rollout process.

```
Shadow Mode
     ↓
1% Canary
     ↓
5% Canary
     ↓
25% Canary
     ↓
100% Deployment
```

Any failed guardrail should trigger the appropriate rollback behavior.

## 4. Frontend vision

The proposed frontend will be called **RiskStream Operations Console**.

It should resemble a professional fintech risk management application.

### Proposed navigation

```
RISKSTREAM
│
├── Overview
│
├── Transaction Operations
│   ├── Live Transaction Replay
│   ├── Transaction Explorer
│   └── Payment Investigation
│
├── Policy Lab
│   ├── Interactive Simulation
│   ├── Policy Comparison
│   └── Review Capacity Analysis
│
├── Model Intelligence
│   ├── Performance Monitoring
│   ├── Feature Drift
│   └── Delayed Outcomes
│
├── Model Lifecycle
│   ├── Model Registry
│   ├── Champion vs Challenger
│   ├── Retraining History
│   └── Deployment & Rollback
│
└── System Health
    ├── Service Status
    ├── Streaming Health
    └── Alerts
```

### Proposed technology stack

|Component|Technology|
|---|---|
|Frontend|React + TypeScript|
|Build tool|Vite|
|Styling|Tailwind CSS|
|UI components|shadcn/ui|
|Charts|Apache ECharts or Recharts|
|Live updates|Server-Sent Events or WebSockets|
|API integration|TanStack Query|
|Animations|Motion|
|Backend|Existing FastAPI|
|Database|Existing PostgreSQL|
|Streaming|Existing Redpanda|
|Feature store|Existing Redis|
|Monitoring|Existing Prometheus and Grafana|
|Model management|Existing MLflow|

These are proposed frontend choices. We haven't finalized or implemented them yet.

### Design direction

- Professional financial application aesthetic.
- Clean, spacious interface.
- Light and dark themes.
- Interactive charts.
- Smooth transaction animations.
- Meaningful status indicators.
- Detailed investigation drawers.
- Consistent typography and numerical formatting.
- Real backend data wherever available.
- Clearly identified simulation scenarios.

Grafana will continue handling infrastructure monitoring, while our custom frontend will focus on fraud operations, decision-making and model management.

## 5. Revised development roadmap

I would organize the remaining work in this order.

| Phase | Development work                                           | Priority             |
| ----- | ---------------------------------------------------------- | -------------------- |
| 7.5   | Frontend architecture, API contracts and simulation design | Critical             |
| 8     | Safe model rollout, shadow scoring, canary and rollback    | High                 |
| 8.1   | Frontend foundation and overview                           | Critical             |
| 8.2   | Transaction replay and investigation                       | Critical             |
| 8.3   | Interactive Policy Lab                                     | Critical             |
| 8.4   | Delayed outcomes and model monitoring                      | High                 |
| 8.5   | Model Release Center                                       | High                 |
| 8.6   | Explainable AI and capacity stress experiments             | Optional enhancement |
| 9     | Load testing, scaling and failure injection                | High                 |
| 10    | Terraform validation and cloud architecture                | Medium               |
| 11    | CI/CD, security hardening and final documentation          | High                 |
| Final | Capstone demonstration, presentation and project report    | Critical             |
## 6. Existing constraints I remember

I will also retain the following project decisions throughout development.

- The development laptop has approximately 5.9 GB usable RAM.
- Resource consumption needs to be considered throughout development.
- AWS deployment is excluded because of cost.
- Terraform will be written and validated without provisioning resources.
- No fabricated performance numbers.
- Existing model evaluation results must remain traceable.
- PaySim handles the online scoring demonstration.
- IEEE-CIS handles the realistic offline fraud benchmark.
- Delayed labels are simulated.
- Model promotion requires evaluation and human approval.
- Every development phase should include testing, documentation, measured results and known limitations.
- The existing architecture and working backend should be reused.
- New dependencies should be discussed according to the project's existing installation workflow.

## 7. The final capstone demonstration

My understanding of the ideal presentation is that the reviewer should be able to perform the following journey.

1. Start a real-time transaction stream.
2. Watch transactions receive fraud scores and decisions.
3. Investigate a suspicious payment.
4. Experiment with fraud decision thresholds.
5. Overload the simulated analyst review queue.
6. Adjust the policy and observe the financial consequences.
7. Advance time and observe delayed fraud confirmations.
8. Investigate model drift.
9. Examine a retrained challenger model.
10. Understand why the challenger was rejected.
11. Observe a controlled model rollout and rollback once Phase 8 is implemented.

The central question your project answers is:

> **How can a financial institution continuously detect, investigate, monitor and manage payment fraud while balancing financial losses, customer experience, operational capacity and model reliability?**

That is the direction I understand for RiskStream going forward.

**I have retained the previous discussion and the existing project context.** The frontend and simulation features are still proposed additions, and I haven't modified the implementation or roadmap files during this review.'

# Complete Workflow with Frontend

![[mermaid-diagram (3).png]]

Every stage should be observable through the frontend.

## 2. How the reviewer will experience it

### Stage 1 — Generate transactions

The reviewer starts the simulation through the frontend.

They can choose a scenario.

- Normal payment traffic
- High transaction volume
- Increased fraud activity
- Suspicious transaction patterns
- Data distribution changes
- Infrastructure failure

The transactions begin flowing through the actual backend infrastructure.

### Stage 2 — Watch real-time fraud detection

The frontend displays incoming transactions dynamically.

_Illustrative interface_

|Transaction|Amount|Fraud probability|Decision|Latency|
|---|--:|--:|---|--:|
|TXN-1001|₹2,500|0.02%|🟢 Approve|32 ms|
|TXN-1002|₹85,000|34.50%|🟡 Review|41 ms|
|TXN-1003|₹1,50,000|96.80%|🔴 Decline|37 ms|
|TXN-1004|₹4,200|0.08%|🟢 Approve|29 ms|

The reviewer can pause the simulation and inspect any transaction.

### Stage 3 — Investigate a transaction

This is where I want to introduce a particularly interesting frontend feature.

### Live Transaction Lifecycle Visualizer

When a reviewer clicks on a transaction, they should see its actual journey through the system.

```
              TRANSACTION TXN-1002
                       │
                       ▼
             Payment Received       ✓
                       │
                       ▼
             Redpanda Published     ✓
                       │
                       ▼
             API Validation         ✓
                       │
                       ▼
             Redis Feature Lookup   ✓
                       │
                       ▼
             Feature Engineering    ✓
                       │
                       ▼
             LightGBM Prediction     ✓
                       │
                       ▼
             Decision Policy        ✓
                       │
                       ▼
             PostgreSQL Storage     ✓
                       │
                       ▼
             MANUAL REVIEW          ⏳
```

Each stage can expand to show:

- Input and output.
- Processing time, where instrumented.
- Features retrieved.
- Model version.
- Decision reasoning.
- Service status.
- Errors and fallback behavior.

We will need additional backend instrumentation and event correlation to capture this accurately.

This could become one of the most memorable aspects of your project.

### Stage 4 — Explain why the transaction was flagged

Using SHAP, if incorporated, the reviewer could examine the reasons behind a prediction.

For example:

|Feature|Contribution to risk|
|---|---|
|Unusually large transaction|High increase|
|Sender balance nearly depleted|High increase|
|Destination transaction frequency|Moderate increase|
|Previous account activity|Small decrease|

The frontend would visualize the actual model contributions for each prediction.

### Stage 5 — Act as a fraud analyst

I would also add a **Manual Review Workspace** to the frontend.

The reviewer can personally act as a fraud analyst.

They can:

- Open a suspicious transaction.
- Examine its risk factors.
- View previous account activity.
- Approve or reject the payment.
- Record an investigation outcome.
- Add investigation notes.

Their actions would be recorded in PostgreSQL with an audit trail. Analyst decisions and subsequently confirmed fraud labels would be stored separately.

This gives the reviewer an active role in the demonstration.

### Stage 6 — Experiment with decision policies

The reviewer opens the Interactive Policy Lab.

They change the decision thresholds and observe how the same transactions would have been handled.

|Metric|Policy A|Policy B|
|---|--:|--:|
|Review rate|3.73%|2.79%|
|Fraud flagged|63.0%|60.8%|
|Estimated cost reduction|50.0%|46.0%|
|Capacity utilization|124.3%|93.0%|

These are based on your existing IEEE-CIS policy results.

The reviewer can select a transaction and see how its decision changes between policies.

Policy experiments will run in an isolated simulation without modifying the active serving policy.

### Stage 7 — Fast-forward time

This is another important interactive feature.

Real fraud confirmations might take days or weeks. During a presentation, we cannot wait that long.

So the frontend should include a **Simulation Time Controller**.

```
Simulation Date: 01 June 2026

[ Play ] [ Pause ] [ +1 Day ] [ +7 Days ] [ +30 Days ]

Playback Speed:  1x   10x   100x   1000x
```

The reviewer advances time and sees previously approved transactions receive simulated fraud confirmations.

The dashboard updates accordingly:

- Confirmed fraud cases.
- Missed fraud cases.
- Matured transactions.
- Precision and recall.
- Estimated losses.
- Model calibration.

The existing delayed-label functionality will support this feature.

### Stage 8 — Simulate changing fraud patterns

The reviewer introduces a controlled scenario where the incoming transaction distribution changes.

The dashboard begins showing:

- Feature distribution changes.
- Increasing fraud probability.
- Changing review volume.
- Feature drift.
- Score drift.
- Relevant alerts.

A possible display would be:

```
MODEL HEALTH

Feature Drift          12.8%     CRITICAL
Alert Threshold        10.0%
Features Monitored     407

Recommended Action:
Investigate distribution changes
```

Your previous drift injection experiment already demonstrated a rise from 4.7% to 12.8%.

The interactive scenario controls still need to be developed.

### Stage 9 — Retrain the model

The reviewer can initiate a retraining workflow through the frontend.

```
RETRAINING PIPELINE

✓ Validate matured data
✓ Prepare training window
✓ Load point-in-time features
✓ Train challenger model
✓ Calibrate probabilities
✓ Optimize decision policy
✓ Register model in MLflow
✓ Generate evaluation report
```

The backend already contains the Prefect retraining flow.

Since a full retraining run previously took approximately 17 minutes on your laptop, we should support two demonstration options:

- **Full training mode** — execute the actual retraining pipeline.
- **Presentation mode** — use a previously completed, traceable training run or a smaller demonstration dataset.

Presentation mode should clearly indicate when recorded results are being replayed.

### Stage 10 — Compare the new model

The reviewer sees the champion and challenger side by side.

They can inspect:

- Model accuracy metrics.
- Financial cost.
- Fraud detection effectiveness.
- Calibration.
- Review capacity.
- Statistical significance.
- Promotion eligibility.

We already have a genuine rejected challenger to demonstrate this process.

### Stage 11 — Deploy or reject the model

Once Phase 8 is completed, the frontend should support controlled deployment demonstrations.

```
Champion Model      ███████████████████░  95%
Challenger Model    █░░░░░░░░░░░░░░░░░░   5%
```

The reviewer can observe:

- Shadow predictions.
- Model disagreements.
- Canary traffic.
- Latency changes.
- Error rates.
- Rollback behavior.

We will need a separate eligible demonstration candidate to show successful deployment because the existing IEEE-CIS challenger failed its promotion gates.

## 3. A unique frontend feature — Live Architecture View

I strongly recommend adding this.

The frontend should contain an interactive, animated architecture diagram showing transactions moving through actual services.

```
  Transaction Generator
           │
           ▼
     ┌───────────┐
     │ Redpanda  │
     └─────┬─────┘
           │
           ▼
     ┌───────────┐       ┌───────────┐
     │  FastAPI  │◄─────►│   Redis   │
     └─────┬─────┘       └───────────┘
           │
           ▼
     ┌───────────┐
     │ ML Model  │
     └─────┬─────┘
           │
           ▼
     ┌───────────┐
     │PostgreSQL │
     └─────┬─────┘
           │
           ▼
     ┌───────────┐
     │Monitoring │
     └───────────┘
```

Each component displays its actual health, throughput and latency where available.

We could demonstrate what happens when Redis becomes unavailable:

1. Redis turns red in the architecture view.
2. The PostgreSQL fallback path becomes active.
3. Transaction scoring continues.
4. Latency changes.
5. Prometheus detects the issue.
6. Redis recovers.
7. The online feature store rebuilds automatically.
8. Normal processing resumes.

Your existing backend already supports much of this recovery behavior. The frontend would make the engineering visible.

## 4. What already exists versus what we need to build

|Functionality|Backend|Frontend|
|---|---|---|
|Transaction replay|✅ Built|Pending|
|Real-time scoring|✅ Built|Pending|
|Redis feature lookup|✅ Built|Pending|
|Transaction storage|✅ Built|Pending|
|Transaction lifecycle tracing|Partial|Pending|
|Explainable AI|Pending|Pending|
|Manual analyst workspace|Partial foundation|Pending|
|Interactive policy simulation|Partial foundation|Pending|
|Delayed labels|✅ Built|Pending|
|Simulation time controller|Partial foundation|Pending|
|Performance monitoring|✅ Built|Pending|
|Drift detection|✅ Built|Pending|
|Interactive drift injection|Experimental foundation|Pending|
|Retraining|✅ Built|Pending|
|Champion/challenger|✅ Built|Pending|
|Shadow deployment|Pending|Pending|
|Canary deployment|Pending|Pending|
|Rollback|Pending|Pending|
|Live architecture visualization|Monitoring foundation|Pending|

## 5. One important architectural decision

Currently, your project has two separate dataset workflows.

- **PaySim** handles real-time transaction processing.
- **IEEE-CIS** handles realistic offline model evaluation and retraining.

To deliver a genuinely unified end-to-end demonstration, we should eventually extend IEEE-CIS to support online inference and streaming, or build a compatible end-to-end demonstration dataset with its own validated serving pipeline.

Otherwise, the demonstration would switch between two datasets halfway through.

We should account for this during Phase 8 planning. This is one of the most important technical considerations for achieving your new objective.

## 6. The final presentation experience

I would design a dedicated **Guided Live Demo** mode in the frontend.

|Time|Demonstration|
|---|---|
|0–1 min|Introduce RiskStream and live architecture|
|1–3 min|Start transaction streaming and scoring|
|3–5 min|Investigate a suspicious transaction|
|5–7 min|Experiment with decision policies|
|7–9 min|Advance time and reveal fraud outcomes|
|9–11 min|Demonstrate drift detection|
|11–13 min|Demonstrate retraining and model comparison|
|13–15 min|Demonstrate controlled deployment and recovery|

The reviewer should also have the freedom to leave the guided demonstration and interact with the system independently.

---

**Yes, achieving this complete live journey will be our primary development objective going forward.**

The frontend will be the control center for the entire RiskStream platform, connecting transaction processing, fraud investigation, business decision-making, monitoring and the ML lifecycle.

Every future phase should contribute towards making this end-to-end demonstration possible.