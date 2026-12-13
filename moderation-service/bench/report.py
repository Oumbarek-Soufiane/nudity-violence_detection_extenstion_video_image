"""Combine scenario results into a Markdown table (for the CI summary and the README)."""
import glob
import json
import os
import sys

ORDER = ["one-at-a-time", "batched", "batched+cache"]
LABEL = {
    "one-at-a-time": "One image per model run, no cache (baseline)",
    "batched": "Micro-batching (up to 16 images / 8 ms)",
    "batched+cache": "Micro-batching + cache, each image seen 3×",
}


def main(folder: str) -> None:
    results = {json.load(open(f))["scenario"]: json.load(open(f)) for f in glob.glob(os.path.join(folder, "*.json"))}
    rows = [results[k] for k in ORDER if k in results]
    if not rows:
        print("No results"); return
    base = results.get("one-at-a-time")
    print("| Scenario | Requests | Throughput | p50 | p95 | Avg batch | Answered from cache | Decided without paid API | Errors |")
    print("|---|---|---|---|---|---|---|---|---|")
    for r in rows:
        tp = f"{r['throughput_img_s']} img/s"
        if base and r is not base and base["throughput_img_s"]:
            tp += f" (×{r['throughput_img_s'] / base['throughput_img_s']:.1f})"
        pct = lambda v: "–" if v is None else f"{v * 100:.0f}%"
        print(f"| {LABEL.get(r['scenario'], r['scenario'])} | {r['requests']} | {tp} | {r['latency_ms']['p50']} ms | "
              f"{r['latency_ms']['p95']} ms | {r['avg_batch_size']} | {pct(r['share_cache'])} | "
              f"{pct(r['share_decided_without_paid_api'])} | {sum(r['errors'].values()) or 0} |")
    r0 = rows[0]
    print(f"\n{r0['unique_images']} unique images from {r0['image_source']}; {r0['concurrency']} concurrent clients; "
          f"{r0['cpu_count']} CPU cores; models: {r0['service_config']['model_version']}.")
    blocked = {r['scenario']: r['decisions'].get('block', 0) for r in rows}
    print(f"Everyday photos blocked (should be 0): {blocked}.")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "bench/results")
