"""Google Search grounding for direct display in AI Controls."""
import http.client
import json
from pathlib import Path
import ssl
import socket

import ai_permissions
import ai_public_web

HOST = 'generativelanguage.googleapis.com'
MODEL = 'gemini-3.5-flash-lite'
KEY = Path('/etc/ai-controls/gemini-search.key')


def format_result(data):
    steps = data.get('steps', [])
    if not any(step.get('type') == 'google_search_result' for step in steps):
        raise ValueError('Google returned no grounded search results')
    blocks = [block for step in steps if step.get('type') == 'model_output'
              for block in step.get('content', []) if block.get('type') == 'text']
    suggestions = [item['search_suggestions'] for step in steps
                   if step.get('type') == 'google_search_result'
                   for item in step.get('result', []) if item.get('search_suggestions')]
    if not blocks or not suggestions or not any(block.get('annotations') for block in blocks):
        raise ValueError('Google returned an incomplete grounded answer')
    return {'model': MODEL, 'blocks': blocks, 'suggestions': suggestions[:5]}


def search(query, permissions):
    ai_permissions.require('search_web', permissions)
    query = ai_public_web.search_query(query)
    url = 'https://' + HOST + '/v1beta/interactions'
    address, port, ip = ai_public_web.destination(url, permissions)
    key = KEY.read_text().strip()
    if not key:
        raise FileNotFoundError('Google Search API key is empty')
    payload = json.dumps({'model': MODEL, 'input': query, 'tools': [{'type': 'google_search'}],
                          'store': False})
    connection = http.client.HTTPConnection(HOST, port, timeout=25)
    try:
        raw = socket.create_connection((ip, port), timeout=25)
        try:
            connection.sock = ssl.create_default_context().wrap_socket(raw, server_hostname=HOST)
        except OSError:
            raw.close()
            raise
        connection.request('POST', address.path, payload,
                           {'x-goog-api-key': key, 'Content-Type': 'application/json'})
        response = connection.getresponse()
        if response.status != 200:
            raise ValueError(f'Google Search API returned HTTP {response.status}')
        return format_result(json.loads(response.read(ai_public_web.MAX_BYTES + 1)))
    finally:
        connection.close()
