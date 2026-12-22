-- Circuit-breaker state machine (D-017). One key prefix per provider+model.
--
-- KEYS[1] = prefix, e.g. nexus:cb:openai:gpt-4o-mini
-- ARGV[1] = op: allow | failure | success
-- ARGV[2] = now in milliseconds
-- ARGV[3] = failure threshold
-- ARGV[4] = failure window in milliseconds
-- ARGV[5] = open cooldown in milliseconds
-- ARGV[6] = max concurrent half-open probes
-- ARGV[7] = probe lease TTL in milliseconds
-- ARGV[8] = unique attempt token (used as the failure set member)
--
-- allow  -> 0 = closed, 2 = half_open (probe granted), -1 = open (denied),
--           -2 = half_open but the probe lease is taken
-- failure/success -> 0 = closed, 1 = open, 2 = half_open

local prefix = KEYS[1]
local op = ARGV[1]
local now = tonumber(ARGV[2])
local threshold = tonumber(ARGV[3])
local window_ms = tonumber(ARGV[4])
local cooldown_ms = tonumber(ARGV[5])
local max_probes = tonumber(ARGV[6])
local probe_ttl_ms = tonumber(ARGV[7])
local token = ARGV[8]

local state_key = prefix .. ':state'
local failures_key = prefix .. ':failures'
local opened_key = prefix .. ':opened_at'
local probes_key = prefix .. ':probes'

local function current_state()
  return redis.call('GET', state_key) or 'closed'
end

if op == 'allow' then
  local state = current_state()
  if state == 'open' then
    local opened_at = tonumber(redis.call('GET', opened_key) or '0')
    if now - opened_at < cooldown_ms then
      return -1
    end
    -- Cooldown elapsed: one replica moves the breaker to half_open and probes.
    redis.call('SET', state_key, 'half_open')
    redis.call('DEL', failures_key)
  elseif state == 'closed' then
    return 0
  end
  local probes = redis.call('INCR', probes_key)
  redis.call('PEXPIRE', probes_key, probe_ttl_ms)
  if probes > max_probes then
    return -2
  end
  return 2
end

if op == 'failure' then
  local state = current_state()
  if state == 'half_open' then
    redis.call('SET', state_key, 'open')
    redis.call('SET', opened_key, now)
    redis.call('DEL', failures_key)
    redis.call('DEL', probes_key)
    return 1
  end
  redis.call('ZADD', failures_key, now, token)
  redis.call('ZREMRANGEBYSCORE', failures_key, 0, now - window_ms)
  redis.call('PEXPIRE', failures_key, window_ms)
  if redis.call('ZCARD', failures_key) >= threshold then
    redis.call('SET', state_key, 'open')
    redis.call('SET', opened_key, now)
    redis.call('DEL', failures_key)
    return 1
  end
  return 0
end

-- success
if current_state() == 'open' then
  -- A late success from an attempt that started before the circuit opened must not
  -- close it.
  return 1
end
redis.call('SET', state_key, 'closed')
redis.call('DEL', opened_key)
redis.call('DEL', failures_key)
redis.call('DEL', probes_key)
return 0
