Virtualization
=========

Install Virtualization Tools included in '@virtualization' group and add users to libvirt group.

On image-based hosts, such as bootc and rpm-ostree systems, the role installs nothing, because packages come from the image. It checks instead that the image provides `libvirt-daemon-kvm`, `libvirt-daemon-config-network`, `virt-install`, `python3-libvirt`, and `python3-lxml`, and fails listing any that are missing.

Requirements
------------

Become


Role Variables
--------------

`libvirt_users`: A list of users to add to the libvirt group.

Dependencies
------------

None

Example Playbook
----------------

```yml
---
- name: Install Virtualization Tools
  hosts: desktop
  become: true
  roles:
    - role: virtualization
      vars:
        libvirt_users:
          - linda
```

License
-------

MIT

