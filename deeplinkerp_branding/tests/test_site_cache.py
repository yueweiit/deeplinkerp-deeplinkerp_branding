from unittest.mock import Mock

import pytest

from deeplinkerp_branding.services import site_cache


def test_site_keys_preserve_wire_format_and_isolate_reservations():
	storage = {}

	def reserve(key, value, *, ex, nx):
		assert ex == 900
		if nx and key in storage:
			return False
		storage[key] = value
		return True

	def tenant(name):
		cache = Mock()
		cache.make_key.side_effect = lambda key: f"{name}|{key}".encode()
		cache.set.side_effect = reserve
		cache.get.side_effect = storage.get
		cache.mget.side_effect = lambda keys: [storage.get(key) for key in keys]
		cache.delete.side_effect = storage.pop
		return cache

	a, b = tenant("a"), tenant("b")
	name = "procurement:oa:42:sent:1"
	assert site_cache.write(a, name, "1", ex=900, nx=True)
	assert not site_cache.write(a, name, "2", ex=900, nx=True)
	assert site_cache.read(b, name) is None
	assert site_cache.write(b, name, "1", ex=900, nx=True)
	assert storage[b"a|procurement:oa:42:sent:1"] == "1"
	site_cache.remove(a, name)
	assert site_cache.read_many(a, [name]) == [None]
	assert site_cache.read_many(b, ["absent", name]) == [None, "1"]
	with pytest.raises(ValueError):
		site_cache.read(b, b"a|key")
