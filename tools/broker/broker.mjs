// Development broker. Credentials come from the same table the EMQX example reads.
import { createHash, timingSafeEqual } from 'node:crypto'
import { readFileSync } from 'node:fs'
import { createServer as createTls } from 'node:tls'
import Aedes from 'aedes'
import pg from 'pg'
import { canPublish, canSubscribe } from './policy.mjs'

const { HIVESCALE_DATABASE_URL: url, BROKER_PORT = '8883', BROKER_HOST = '127.0.0.1', BROKER_CERT, BROKER_KEY } = process.env
if (!url || !BROKER_CERT || !BROKER_KEY) throw new Error('Start this through tools/dev.py')
const db = new pg.Pool({ connectionString: url, max: 3 })
db.on('error', e => console.error('database', e.message))

const refuse = code => Object.assign(new Error('refused'), { returnCode: code })
const aedes = new Aedes({
  concurrency: 500,
  queueLimit: 10000,
  async authenticate (client, username, password, done) {
    try {
      const { rows: [row] } = await db.query(
        'select salt, password_hash, is_service from mqtt_credentials where username=$1 and enabled', [username ?? ''])
      const hash = createHash('sha256').update((row?.salt ?? '') + (password ?? '')).digest()
      if (!row || !timingSafeEqual(hash, Buffer.from(row.password_hash, 'hex'))) return done(refuse(4), false)
      // A board may connect only as itself, so it cannot evict another client id.
      if (!row.is_service && client.id !== username) return done(refuse(2), false)
      client.identity = { username, service: row.is_service }
      done(null, true)
    } catch (e) { console.error('auth', e.message); done(refuse(3), false) }
  },
  authorizePublish (client, packet, done) {
    const ok = client?.identity && canPublish(client.identity, packet.topic, packet.retain)
    if (!ok) console.warn(`DENY publish ${client?.id} ${packet.topic}`)
    done(ok ? null : new Error('not authorized'))
  },
  authorizeSubscribe (client, sub, done) {
    const ok = canSubscribe(client.identity, sub.topic)
    if (!ok) console.warn(`DENY subscribe ${client.id} ${sub.topic}`)
    done(null, ok ? sub : null)
  }
})
aedes.on('client', c => console.log('connected', c.id))
aedes.on('clientDisconnect', c => console.log('disconnected', c.id))
createTls({ cert: readFileSync(BROKER_CERT), key: readFileSync(BROKER_KEY) }, aedes.handle)
  .listen(Number(BROKER_PORT), BROKER_HOST, () => console.log(`MQTT over TLS on ${BROKER_HOST}:${BROKER_PORT}`))
