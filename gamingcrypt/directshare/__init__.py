"""DirectShare: two computers joined by a cable (Ethernet, a USB Ethernet adapter, USB-C /
Thunderbolt) see each other's files - no router, no IP addresses, no passwords.

The engine (config, links, discovery, engine, sharing) is DirectShare's own
(github.com/KsmBl/directshare), speaking the same protocol: the PC runs the DirectShare
app, this device switches it on in Settings -> Network. service.py ties it to Qt.
"""
