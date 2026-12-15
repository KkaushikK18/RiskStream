Phase 9 — Final architectural decisions
1. Load testing tool
Decision — Locust + psutil
Tool	Purpose
Locust	Load generation, concurrent users and traffic simulation
psutil	CPU, RAM and process resource monitoring
Playwright	Browser performance and frontend responsiveness
Prometheus	Service-level metrics when resources permit
Grafana	Visualization of collected performance metrics


Add Locust and psutil as testing dependencies, preferably in a separate requirements-load.txt or optional dependency group.

Locust also provides a web interface, which will be useful during your capstone presentation.
2. Which deployment environment to test?
Decision — Test both environments sequentially.
Environment	Purpose
Host-run console stack	Validate your actual capstone demonstration environment
Docker Compose application profile	Measure containerized deployment performance
Multi-replica deployment	Evaluate horizontal scalability under a separate controlled experiment


I would divide this into three stages.
Stage A — Host environment
Test the application exactly as you currently demonstrate it.
Stage B — Containerized environment
Test the equivalent workload inside Docker and compare resource consumption, throughput and latency.
Stage C — Horizontal scaling
Add the missing infrastructure required for replica testing.
- Load balancer.
- Multiple API replicas.
- IEEE-CIS scoring worker containers.
- Replay runner container.
- Shared PostgreSQL, Redis and Redpanda.
- Coordinated consumer groups.
Compare one replica against two replicas if memory permits. Defer larger replica experiments to the cloud environment if necessary.

This gives you a meaningful scalability experiment for your final project report.
3. Memory management during testing
Decision — Use lightweight monitoring during measured runs and run full observability separately.

With approximately 0.9 GB of available memory, we should avoid introducing unnecessary measurement interference.
Service	During measured runs
PostgreSQL	✅ Running
Redis	✅ Running
Redpanda	✅ Running
RiskStream API	✅ Running
Required scoring workers	✅ Running
Required replay runner and relay	✅ Running
Locust	✅ Running
psutil	✅ Running
Prometheus	Conditional on available memory
Grafana	❌ Stopped
MLflow	❌ Stopped
Additional monitoring containers	❌ Stopped


We should conduct separate observability-enabled experiments to measure monitoring overhead and demonstrate dashboards.

Every test should record its available memory, CPU utilization and active service configuration. If the machine starts excessive paging, the test should stop and report resource exhaustion.
4. Dataset selection
Decision — Use both PaySim and IEEE-CIS with clearly defined responsibilities.

I completely agree with this recommendation.
Testing scenario	PaySim	IEEE-CIS
Raw API throughput	✅	✅
High-volume stress testing	✅	Limited
Failure injection	✅	✅
Redis failure recovery	✅	Where applicable
Streaming throughput	✅	✅
Transaction lifecycle		✅
Concurrent console users		✅
Explainable AI performance		✅
Policy simulation		✅
Drift monitoring		✅
Simulation clock		✅
Guided demonstration		✅
Model rollout overhead	✅	✅
Long-duration soak testing	✅	✅


PaySim remains valuable for controlled infrastructure experiments. IEEE-CIS establishes the performance characteristics of your actual capstone workflow.

We should report their results separately because their feature processing and inference workloads differ.
5. Load levels
Decision — Use progressive load testing with adaptive limits.
API testing
Level	Target request rate
Smoke test	1 request/sec
Baseline	5 requests/sec
Light load	10 requests/sec
Moderate load	25 requests/sec
Heavy load	50 requests/sec
Stress	100 requests/sec
Capacity discovery	Increase progressively if stable


These are proposed offered loads. The system's measured successful throughput may be substantially different.
Console concurrency testing
Level	Concurrent users
Single presenter	1
Small review panel	3
Multiple analysts	5
Moderate concurrency	10
Heavy concurrency	20
Stress	50, if resources permit


Use Locust for simulated API and event-stream clients, with a small number of real Playwright browsers to measure rendering performance.

Running 50 actual browser instances would place considerable pressure on your laptop.
6. Soak testing duration
Decision — Use multiple durations, with a mandatory 60-minute soak test as the local acceptance goal.
Test	Duration
Smoke test	1 minute
Warm-up	2 minutes
Baseline test	5 minutes
Load test	10 minutes per selected level
Stress test	Until saturation or safety limit
Spike test	5–10 minutes
Recovery test	5–10 minutes
Short soak	15 minutes
Final local soak	60 minutes
Extended soak	2–4 hours, subject to resources
Cloud soak	8–24 hours in a later phase


The soak test should measure:
- Memory growth and possible memory leaks.
- Database connection utilization.
- Browser heap and DOM growth.
- Consumer lag.
- Increasing response times.
- Failed transactions.
- Duplicate predictions.
- Lost events.
- Worker stability.
- Recovery after the load ends.
7. SLO targets
Decision — Establish provisional targets before testing and finalize defensible SLOs using measured evidence.

This prevents us from simply choosing targets that the system already satisfies.
Proposed initial performance targets
Metric	Provisional target
PaySim scoring P95	≤ 100 ms
IEEE-CIS scoring P95	≤ 250 ms
Scoring P99	≤ 500 ms
Successful request rate	≥ 99%
Transaction lifecycle retrieval P95	≤ 1 second
AI explanation P95	≤ 5 seconds
Policy simulation P95	≤ 1 second
Performance monitoring P95	≤ 2 seconds
Drift monitoring P95	≤ 5 seconds
Event-to-screen delay P95	≤ 2 seconds
Event-stream reconnection P95	≤ 5 seconds
Worker recovery after restart	≤ 30 seconds


These are proposed engineering targets at a subsequently specified sustainable workload. They are not achieved results or industry guarantees.
Mandatory correctness requirements
Some requirements should remain fixed regardless of system performance.
Metric	Required result
Lost acknowledged transactions after recovery	0
Duplicate persisted business decisions	0
Unauthorized successful operations	0
Cross-scenario data leakage	0
Premature fraud label exposure	0
Incorrect model routing	0
Historical decision mutation	0
Simulation clock rewind	0


If a performance target is missed, we investigate the bottleneck, optimize and retest. We preserve the original target and document any justified revision.
8. Failure injection experiments
I would include the following controlled experiments using isolated test resources.
Failure	Expected behaviour
Scoring worker termination	Resume processing without duplicate decisions
Redis unavailability	Documented fallback or controlled failure
PostgreSQL interruption	Safe failure and recovery
Redpanda interruption	Recover processing without losing durable records
API restart	Restore persistent scenario state
Outbox relay termination	Publish outstanding events after recovery
Duplicate message delivery	Preserve idempotency
Browser network disconnection	Reconnect and recover missing checkpoints
Candidate model failure	Protect baseline serving
Excessive incoming traffic	Controlled load shedding
Multiple simultaneous viewers	Maintain isolation and consistent evidence


All destructive failure experiments should run against disposable environments, preserving your existing demonstration data.
9. Recommended Phase 9 breakdown
I would implement Phase 9 in the following order.
Phase	Module
9.1	Environment preparation and resource assessment
9.2	Locust framework and workload generation
9.3	Resource monitoring and evidence collection
9.4	Baseline API performance benchmarking
9.5	Progressive load and capacity testing
9.6	Streaming pipeline throughput and consumer lag
9.7	Console concurrency and browser performance
9.8	Stress and spike testing
9.9	Infrastructure failure injection and recovery
9.10	Model serving and rollout overhead
9.11	Containerized deployment benchmarking
9.12	Horizontal scaling experiments
9.13	Soak testing and memory leak investigation
9.14	Bottleneck identification, optimization and retesting
9.15	Final SLOs, capacity planning and validation report


10. One additional feature I strongly recommend
Since this is your capstone, I would also add a System Resilience and Performance Dashboard to the frontend after collecting the Phase 9 evidence.

It could contain:
- Live transaction throughput.
- P50, P95 and P99 latency graphs.
- CPU and memory utilization.
- Kafka consumer lag.
- Successful and failed requests.
- Service health indicators.
- Recovery timelines.
- SLO compliance.
- Historical load-test comparison.
- Single-replica versus multi-replica comparisons.
You could demonstrate a controlled worker failure during your presentation, show the backlog increasing and then show the system recovering without losing transactions. Use recorded evidence as a fallback if live failure injection is impractical during the presentation.

That would make a particularly strong addition to your existing guided demonstration.
My final recommendation: Proceed with Locust, psutil, both datasets, sequential host and Docker testing, resource-aware replica experiments, a 60-minute local soak test and evidence-based SLOs with predefined targets.

Phase 9 should establish three things about RiskStream — how fast it operates, how much workload it can sustain, and how reliably it recovers when something goes wrong.