done = function(summary, latency, requests)
  local duration_seconds = summary.duration / 1000000
  local requests_per_second = summary.requests / duration_seconds
  local connect_errors = summary.errors.connect or 0
  local read_errors = summary.errors.read or 0
  local write_errors = summary.errors.write or 0
  local timeout_errors = summary.errors.timeout or 0
  local status_errors = summary.errors.status or 0
  local network_errors = connect_errors + read_errors + write_errors + timeout_errors

  io.write(string.format(
    "WRK_JSON:{\"duration_seconds\":%.6f,\"total_requests\":%d,\"requests_per_second\":%.6f,\"avg_latency_ms\":%.6f,\"p95_latency_ms\":%.6f,\"p99_latency_ms\":%.6f,\"errors\":%d,\"non_200_responses\":%d}\n",
    duration_seconds,
    summary.requests,
    requests_per_second,
    latency.mean / 1000,
    latency:percentile(95.0) / 1000,
    latency:percentile(99.0) / 1000,
    network_errors,
    status_errors
  ))
end
