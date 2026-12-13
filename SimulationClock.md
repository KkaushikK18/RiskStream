## 1. Why do we even need a simulation clock?

Imagine someone makes a ₹50,000 transaction using a stolen credit card.

Your fraud detection system immediately processes it.

|Property|Value|
|---|---|
|Transaction time|10:00 AM|
|Fraud probability|37.86%|
|System decision|REVIEW|
|Actual fraud status|Unknown|

Now, how does the bank know whether this transaction was actually fraudulent?

- A fraud analyst might investigate it after two hours.
- The customer might report an unauthorized transaction the next day.
- A chargeback might arrive after 15 days.

Until then, the bank doesn't necessarily know the actual outcome.

This is called **Delayed Feedback or Delayed Labeling** in machine learning.

Your Simulation Clock reproduces this behaviour without requiring you to actually wait for hours or days.

---

## 2. What does "Time since final payment" mean?

Suppose you replay 1,024 transactions.

Each transaction already has its own historical transaction timestamp in the IEEE-CIS dataset.

For your current demonstration scenario, the final payment occurs at **2 May 2026, 3:12:44 PM UTC**, in simulated time.

That becomes your reference point.

```
Transaction 1
     │
Transaction 2
     │
Transaction 3
     │
    ...
     │
Transaction 1024
     │
     ▼
  3:12 PM ───── Batch end
     │
  4:12 PM ───── 1 hour
     │
  5:12 PM ───── 2 hours
     │
  Next day ──── 1 day
     │
  After 30 days
```

When you select different times, you are effectively asking the system:

> If this much time had passed since the final transaction, which transaction outcomes would the bank have received by now?

---

## 3. What happens when you select each option?

Let's use your actual 1,024-payment demonstration scenario.

### Before advancing the clock

All 1,024 transactions have already been scored.

|Decision|Count|
|---|--:|
|APPROVE|967|
|REVIEW|24|
|DECLINE|33|
|Total|1,024|

However, no simulated outcomes have been released yet.

The model has made its predictions, but the system has no released feedback to evaluate them against.

### A. Batch end

You are setting the simulated current time to the timestamp of the final payment.

|Metric|Value|
|---|--:|
|Released outcomes|7|
|Unknown outcomes|1,017|
|Coverage|0.68%|

**Why are seven outcomes already available when no additional time has passed?**

Because all 1,024 transactions didn't happen simultaneously.

Some earlier transactions occurred hours before the final transaction. Their simulated investigation results have already arrived by batch end.

### B. 1 hour

You are moving the simulated time to one hour after the final payment.

|Metric|Value|
|---|--:|
|Released outcomes|8|
|Unknown outcomes|1,016|
|Coverage|0.78%|

One additional outcome has become available.

### C. 2 hours

|Metric|Value|
|---|--:|
|Released outcomes|9|
|Unknown outcomes|1,015|
|Coverage|0.88%|

Another outcome has arrived.

Interestingly, this is where your demonstration transaction `ieee_3405305` receives its fraud confirmation.

### D. 1 day

You are simulating 24 hours passing since the final payment.

Additional investigation results and eligible chargebacks can become available.

### E. 30 days

|Metric|Value|
|---|--:|
|Released outcomes|32|
|Unknown outcomes|992|
|Coverage|3.13%|

By this point, the configured feedback window has matured for your demonstration cohort.

However, many transactions still have no observable feedback.

**Remember:** These time options are absolute.

If you select 1 hour and then 2 hours, the clock reaches two hours after batch end. It doesn't reach three hours.

---

## 4. Let's understand it using your exact transaction

Your demonstration transaction has the following properties.

|Property|Value|
|---|---|
|Transaction ID|`ieee_3405305`|
|Amount|134.95 dataset units|
|Fraud probability|37.86%|
|Decision|REVIEW|
|Transaction time|12:24:46 PM|
|Batch end|3:12:44 PM|
|Simulated feedback arrival|5:00:59 PM|

All times are in simulated UTC.

Now observe its journey.

```
12:24:46 PM
Transaction happens
        │
        ▼
Model predicts 37.86% fraud probability
        │
        ▼
Policy sends transaction for REVIEW
        │
        ▼
 3:12:44 PM — Batch end
 Actual outcome: UNKNOWN
        │
        ▼
 4:12:44 PM — 1 hour
 Actual outcome: UNKNOWN
        │
        ▼
 5:00:59 PM — Simulated investigation result arrives
        │
        ▼
 5:12:44 PM — 2 hours
 Actual outcome: FRAUD
```

This is exactly why the transaction remains unknown when you select one hour but displays fraud when you select two hours.

Its simulated feedback arrived between those two checkpoints.

---

## 5. But where are these outcomes coming from?

This is something your reviewers might definitely ask.

The IEEE-CIS dataset already contains a column called `isFraud`.

- `0` means legitimate.
- `1` means fraudulent.

However, in a real banking environment, this information would generally be unavailable at prediction time.

Your project therefore separates the prediction process from the feedback process.

```
           IEEE-CIS Dataset
                   │
         ┌─────────┴─────────┐
         ▼                   ▼
 Transaction features    Actual isFraud
         │                   │
         ▼                   ▼
    ML Prediction      Label Simulator
         │                   │
         ▼                   ▼
    Policy Decision    Simulated delay
         │                   │
         │             Simulation Clock
         │                   │
         └─────────┬─────────┘
                   ▼
           Model Evaluation
```

The model makes its prediction without access to the actual fraud label.

The simulator uses the historical ground truth to determine which feedback would eventually become observable and when.

**The historical fraud labels are real dataset labels. The feedback arrival times are simulated.**

The IEEE-CIS dataset does not provide the actual investigation completion and chargeback arrival times used here.

---

## 6. Why are only 32 outcomes available even after 30 days?

This is another very important concept in your project.

It is called **Selective Labeling**.

Consider how the different decisions affect feedback availability under your project's current simulation rules.

|System decision|Actual status|How feedback arrives|
|---|---|---|
|APPROVE|Fraud|Delayed chargeback|
|APPROVE|Legitimate|Remains unlabelled|
|REVIEW|Fraud detected by analyst|Analyst investigation|
|REVIEW|Fraud missed by analyst|Delayed chargeback|
|REVIEW|Legitimate|Analyst confirmation|
|DECLINE|Fraud|Unobserved|
|DECLINE|Legitimate|Unobserved|

### Why do legitimate approved transactions remain unlabelled?

Imagine you purchase groceries for ₹500.

The transaction gets approved and everything works normally.

Do you call your bank the next day to confirm that the transaction was legitimate?

Usually, no.

Similarly, if a bank declines a transaction, it may never discover what would have happened if it had approved it.

Your project models these limitations.

That is why:

**Unknown does not mean legitimate.**

And 32 released outcomes does not mean there were only 32 fraudulent transactions.

---

## 7. What is happening technically when you click Advance clock?

Internally, the system performs the following operations.

1. Retrieves the selected scenario and its transaction range.
2. Verifies that all expected transactions have been scored.
3. Calculates the final transaction timestamp.
4. Adds the selected elapsed time.
5. Determines which simulated labels are due.
6. Stores newly available outcomes in PostgreSQL.
7. Publishes outcome checkpoints to the console's live event feed.
8. Updates the transaction lifecycle and investigation comparison.
9. Records the advancement in the audit history.

The fundamental calculation is:

```
Simulated Current Time
    = Final Transaction Time + Selected Elapsed Time
```

An outcome becomes visible when:

```
Feedback Arrival Time ≤ Simulated Current Time
```

The original model prediction, policy decision and manual analyst finding remain unchanged.

Also, your manual investigation finding does not determine the simulator's outcome. This allows you to compare your judgment against independently released evidence.

---

## 8. What makes this unique in your capstone?

A conventional fraud detection project usually follows this workflow.

```
Dataset → Train model → Predict → Calculate accuracy
```

Your project demonstrates a much more realistic operational workflow.

```
Live transaction
       ↓
Real-time prediction
       ↓
Business decision
       ↓
Human investigation
       ↓
Delayed feedback
       ↓
Selective outcome availability
       ↓
Performance evaluation
       ↓
Drift monitoring
       ↓
Retraining and model governance
```

The remaining console phases will expose the later monitoring and governance stages.

## 9. How to explain this to your reviewers

You can say:

> In real-world fraud detection, predictions are instantaneous, but fraud confirmation may take hours or even weeks. We implemented an interactive simulation clock that reproduces delayed and selectively available feedback. This allows us to demonstrate how transaction outcomes become available over time, evaluate previous decisions and eventually monitor model performance without waiting for actual days to pass.

**The most important thing to understand is that the Simulation Clock advances the availability of knowledge.** It doesn't change the original transaction, rerun the model or artificially increase its fraud probability.