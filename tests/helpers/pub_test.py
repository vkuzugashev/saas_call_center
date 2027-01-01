import json, pika

body = json.dumps({'uniqueid': 'test.9', 'start': '2026-12-22T13:45:00', 'end': None,
                   'caller': 'u', 'callee': '79991234567', 'tenant_id': 'co-ac4f05',
                   'call_status': 'ANSWER'})
c = pika.BlockingConnection(pika.ConnectionParameters('localhost', port=5672))
ch = c.channel()
ch.queue_declare('calls')
ch.basic_publish(exchange='', routing_key='calls', body=body)
c.close()
print('published to calls queue')
