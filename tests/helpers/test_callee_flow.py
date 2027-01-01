import json, sys, os

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'services', 'app_call'))
import app as app_mod

class FakeRedis:
    def __init__(self):
        self.data = {}
    def get(self, key):
        v = self.data.get(key)
        return v.encode() if isinstance(v, str) else v
    def setex(self, key, ttl, value):
        self.data[key] = value if isinstance(value, str) else value.decode()
    def delete(self, key):
        self.data.pop(key, None)

app_mod.redis_client = FakeRedis()

dialbegin = {'event': 'DialBegin', 'params': {
    'DestChannel': 'PJSIP/co-1a634e-2001-00000003', 'DestChannelStateDesc': 'Down',
    'DestCallerIDNum': '<unknown>', 'DestContext': 'tenant-internal', 'DestExten': 's',
    'DestUniqueid': '1797919357.3', 'DestLinkedid': '1797919357.3', 'DestTenantid': 'co-1a634e',
    'DialString': 'co-1a634e-2001', 'Tenantid': 'co-1a634e'}}

varset = {'event': 'VarSet', 'params': {
    'Channel': 'PJSIP/co-1a634e-2001-00000003', 'ChannelStateDesc': 'Up',
    'CallerIDNum': '<unknown>', 'Context': 'tenant-internal', 'Exten': '79991234567',
    'Priority': '2', 'Uniqueid': '1797919357.3', 'Linkedid': '1797919357.3',
    'Tenantid': 'co-1a634e', 'Variable': 'TENANT_ID', 'Value': ''}}

hangup = {'event': 'Hangup', 'params': {
    'Channel': 'PJSIP/co-1a634e-2001-00000003', 'ChannelStateDesc': 'Up',
    'CallerIDNum': '<unknown>', 'Context': 'tenant-internal', 'Exten': '79991234567',
    'Uniqueid': '1797919357.3', 'Linkedid': '1797919357.3', 'Tenantid': 'co-1a634e',
    'Cause': '21', 'Cause-txt': 'Call Rejected'}}

app_mod.event_parse_and_route(json.dumps(dialbegin))
app_mod.event_parse_and_route(json.dumps(varset))
app_mod.event_parse_and_route(json.dumps(hangup))

stored = app_mod.store_to_queue.__self__ if False else None
# store_to_queue appends to module-level queue (pika) — emulate: read redis row instead
row = app_mod.redis_client.data.get('call:1797919357.3')
print('redis callee after flow:', json.loads(row).get('callee') if row else 'ROW MISSING')
print('redis caller:', json.loads(row).get('caller') if row else 'ROW MISSING')
