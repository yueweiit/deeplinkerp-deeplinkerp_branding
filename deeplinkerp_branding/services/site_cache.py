"""Raw site-scoped Redis operations for atomic reservations and batched JSON.

Frappe set_value pickles data and does not provide SET NX. Keep the existing
wire format and expiry, and accept only logical names, never prebuilt Redis keys.
"""


def _key(cache, name):
	if not isinstance(name, str) or not name:
		raise ValueError("Expected a logical cache name")
	return cache.make_key(name)


def write(cache, name, value, *, ex, nx=False):
	return cache.set(_key(cache, name), value, ex=ex, nx=nx)


def read(cache, name):
	return cache.get(_key(cache, name))


def read_many(cache, names):
	return cache.mget([_key(cache, name) for name in names])


def remove(cache, name):
	return cache.delete(_key(cache, name))
