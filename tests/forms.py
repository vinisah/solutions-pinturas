"""Envio de formulários reais: obtém os campos ocultos retornados pelo GET."""
from html.parser import HTMLParser


class HiddenInputs(HTMLParser):
    def __init__(self):
        super().__init__()
        self.values = {}

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == 'input' and attrs.get('type') == 'hidden' and attrs.get('name'):
            self.values[attrs['name']] = attrs.get('value', '')


def form_data(client, url, data=None):
    response = client.get(url)
    parser = HiddenInputs()
    parser.feed(response.get_data(as_text=True))
    values = parser.values
    values.update(data or {})
    return values


def post_form(client, url, *, data=None, **kwargs):
    return client.post(url, data=form_data(client, url, data), **kwargs)
