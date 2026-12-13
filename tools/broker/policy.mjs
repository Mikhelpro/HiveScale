// Mirrors infra/emqx/acl.conf. A board may only use its own topics, in one direction each.
const ROOT = 'hivescale/v1/devices/'
const UP = ['telemetry', 'status', 'ack']     // board to cloud
const DOWN = ['command', 'receipt']           // cloud to board

const split = topic => {
  if (!topic.startsWith(ROOT)) return null
  const parts = topic.slice(ROOT.length).split('/')
  return parts.length === 2 ? parts : null
}

export function canPublish ({ username, service }, topic, retain) {
  const parts = split(topic)
  if (!parts || /[+#]/.test(topic)) return false
  const [device, suffix] = parts
  if (retain && suffix !== 'status') return false  // only state may be retained, never commands
  return service ? DOWN.includes(suffix) : device === username && UP.includes(suffix)
}

export function canSubscribe ({ username, service }, filter) {
  const parts = split(filter)
  if (!parts) return false
  const [device, suffix] = parts
  return service ? UP.includes(suffix) : device === username && DOWN.includes(suffix)
}
