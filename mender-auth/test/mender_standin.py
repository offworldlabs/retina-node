"""
Local stand-in for the Mender server's device auth endpoint.

Records every auth request as one JSON line and answers the way the real
server answers a device that is pending at first and accepted afterwards:
401 with a JSON error to the first request, then 200 with the raw token as
an application/jwt body. Listens on 127.0.0.1 only.

    python3 mender_standin.py RECORD_FILE [--port 18461]
"""

import argparse
import base64
import json
from http.server import BaseHTTPRequestHandler, HTTPServer

AUTH_REQUESTS = '/api/devices/v1/authentication/auth_requests'


def b64url(data):
    return base64.urlsafe_b64encode(data).rstrip(b'=').decode()


FAKE_JWT = '.'.join([
    b64url(json.dumps({'alg': 'none', 'typ': 'JWT'}).encode()),
    b64url(json.dumps({'sub': 'fake-device', 'iss': 'mender-standin'}).encode()),
    b64url(b'fake-signature'),
])


class AuthHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_error(404)

    def do_POST(self):
        if self.path != AUTH_REQUESTS:
            self.send_error(404)
            return
        body = self.rfile.read(int(self.headers.get('Content-Length', '0')))
        request = json.loads(body)
        record = {
            'signature': self.headers.get('X-MEN-Signature'),
            'body_b64': base64.b64encode(body).decode(),
            'id_data': json.loads(request['id_data']),
            'pubkey': request['pubkey'],
            'tenant_token': request.get('tenant_token'),
        }
        with open(self.server.record_file, 'a') as f:
            f.write(json.dumps(record) + '\n')

        self.server.requests += 1
        if self.server.requests == 1:
            self.reply(401, 'application/json; charset=utf-8',
                       json.dumps({'error': 'dev auth: unauthorized', 'request_id': 'standin'}))
        else:
            self.reply(200, 'application/jwt', FAKE_JWT)

    def reply(self, status, content_type, text):
        payload = text.encode()
        self.send_response(status)
        self.send_header('Content-Type', content_type)
        self.send_header('Content-Length', str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)


def main():
    parser = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    parser.add_argument('record_file')
    parser.add_argument('--port', type=int, default=18461)
    args = parser.parse_args()

    server = HTTPServer(('127.0.0.1', args.port), AuthHandler)
    server.record_file = args.record_file
    server.requests = 0
    server.serve_forever()


if __name__ == '__main__':
    main()
