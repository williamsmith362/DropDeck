"""Local signing and installation worker. One request per process, via stdin."""
import base64
import datetime as dt
import copy
from concurrent.futures import ThreadPoolExecutor
import errno
import hashlib
import json
import os
import plistlib
import re
import secrets
import shutil
import signal
import stat
import subprocess as sp
import sys
import tempfile
import threading
import unicodedata
import zipfile
from pathlib import Path

MIN_FREE = 256 << 20
UDID = re.compile(r'(?:[a-fA-F0-9]{8}-[a-fA-F0-9]{16}|[a-fA-F0-9]{40})')
ROOTS = ('/opt/homebrew', '/usr/local')
TOOLS = {n: [root + '/bin/' + n for root in ROOTS] for n in
         ('idevice_id', 'ideviceinfo', 'ideviceinstaller', 'zsign')}
TOOLS['openssl'] = [r + '/opt/openssl@3/bin/openssl' for r in ROOTS] + [
    r + '/opt/openssl@4/bin/openssl' for r in ROOTS] + ['/usr/bin/openssl']


class Problem(Exception):
    pass


def emit(event, **fields):
    print(json.dumps(dict(event=event, **fields)), flush=True)


def tool(name):
    for path in TOOLS[name]:
        if os.access(path, os.X_OK) and os.path.isfile(path):
            return path
    raise Problem('Missing ' + name + '. Check the Homebrew signing tools listed in README.txt.')


def run(args, data=b'', timeout=20, **kw):
    try:
        return sp.run(args, input=data, stdout=sp.PIPE, stderr=sp.PIPE,
                      timeout=timeout, **kw)
    except sp.TimeoutExpired:
        raise Problem('A tool timed out. Unlock your phone and try again.')
    except OSError:
        raise Problem('Could not start ' + Path(args[0]).name + '. Check the Homebrew signing tools listed in README.txt.')


def ids(routes=None):
    # Network first so that a connected cable always takes precedence.
    result = {}
    binary = tool('idevice_id')
    failures = 0
    for flag, kind in [('-n', 'Wi-Fi'), ('-l', 'USB')]:
        p = run([binary, flag], timeout=8)
        if p.returncode:
            failures += 1
            continue
        for line in p.stdout.decode(errors='replace').splitlines():
            word = line.strip().partition(' ')[0].partition('\t')[0]
            if UDID.fullmatch(word):
                result[word.lower()] = (word, kind)
                if routes is not None:
                    routes.setdefault(word.lower(), []).append(kind)
    if failures == 2:
        raise Problem('Device discovery failed. Connect by USB and tap Trust.')
    return result


def discover():
    found = []
    for key, (device, kind) in sorted(ids().items()):
        name = 'iPhone'
        try:
            arg = ['-n'] if kind == 'Wi-Fi' else ['-l']
            proc = run([tool('idevice_id')] + arg + [device], timeout=3)
            if not proc.returncode:
                text = proc.stdout.decode(errors='replace').strip().splitlines()
                if text and not UDID.fullmatch(text[0]):
                    name = text[0][:55]
        except Problem:
            pass
        found.append(dict(id=key, name=name, link=kind))
    return found


def target(device):
    if not isinstance(device, str) or not UDID.fullmatch(device):
        raise Problem('Select a paired iPhone first.')
    hit = ids().get(device.lower())
    if not hit:
        raise Problem('Selected phone is offline. Unlock it, check Wi-Fi or connect by USB.')
    return hit


def battery_percent(value):
    match = re.fullmatch(r'(\d{1,3})\s*%?', str(value).strip())
    if match and int(match[1]) <= 100:
        return int(match[1])
    return None


def bluetooth_batteries():
    try:
        result = run(['/usr/sbin/system_profiler', 'SPBluetoothDataType', '-json'], timeout=5)
        report = json.loads(result.stdout).get('SPBluetoothDataType', [])
    except (Problem, ValueError):
        report = []
    try:
        result = run(['/usr/sbin/ioreg', '-a', '-r', '-k', 'BatteryPercent'], timeout=3)
        hid = plistlib.loads(result.stdout) if result.stdout else []
    except (Problem, plistlib.InvalidFileException, ValueError):
        hid = []

    levels = {}
    for controller in report:
        for entry in controller.get('device_connected', []):
            for name, props in entry.items():
                parts = {}
                for key, label in [('Main', 'Battery'), ('Left', 'Left'), ('Right', 'Right'), ('Case', 'Case')]:
                    percent = battery_percent(props.get('device_batteryLevel' + key))
                    if percent is not None:
                        parts[label] = percent
                levels[name] = parts
    for device in hid:
        name = device.get('Product')
        transport = str(device.get('Transport', '')).lower()
        percent = battery_percent(device.get('BatteryPercent'))
        if name and percent is not None and (name in levels or 'bluetooth' in transport):
            parts = levels.setdefault(name, {})
            if not parts:
                parts['Battery'] = percent
    return [dict(name=name, levels=parts) for name, parts in levels.items() if parts]


def batteries(req):
    accessories = bluetooth_batteries()
    phone = None
    device = req.get('device')
    link = req.get('link')
    if isinstance(device, str) and UDID.fullmatch(device):
        try:
            if link not in ('Wi-Fi', 'USB'):
                device, link = target(device)
            cmd = [tool('ideviceinfo'), '-u', device]
            if link == 'Wi-Fi':
                cmd.append('-n')
            result = run(cmd + ['-q', 'com.apple.mobile.battery', '-x'], timeout=4)
            if not result.returncode:
                state = plistlib.loads(result.stdout)
                percent = battery_percent(state.get('BatteryCurrentCapacity'))
                if percent is not None:
                    phone = dict(percent=percent, charging=state.get('BatteryIsCharging') is True)
        except (Problem, plistlib.InvalidFileException, ValueError):
            pass
    return dict(accessories=accessories, phone=phone, link=link if phone else '')


def stamp(value):
    if value.tzinfo:
        return int(value.timestamp())
    return int(value.replace(tzinfo=dt.timezone.utc).timestamp())


def read_small(path, suffix):
    path = Path(path)
    if path.suffix.lower() != suffix or not path.is_file() or path.stat().st_size > (12 << 20):
        raise Problem('Choose a valid ' + suffix + ' file.')
    return path.read_bytes()


def profile_data(raw):
    # Validate the CMS signature without installing a trust anchor. iOS makes
    # the final trust and revocation decision on the actual installation.
    r = run([tool('openssl'), 'smime', '-verify', '-inform', 'DER', '-noverify'], raw)
    if r.returncode:
        raise Problem('Profile signature could not be read. Export the original mobileprovision again.')
    try:
        doc = plistlib.loads(r.stdout)
        if not isinstance(doc.get('ExpirationDate'), dt.datetime):
            raise ValueError()
        if not doc.get('DeveloperCertificates') or not doc.get('Entitlements', {}).get('application-identifier'):
            raise ValueError()
        return doc
    except Exception:
        raise Problem('The provisioning profile is incomplete.')


def certificate(raw_path, password):
    if any(v in password for v in ('\n', '\r', '\0')):
        raise Problem('The certificate password must be a single line.')
    ssl = tool('openssl')
    cmd = [ssl, 'pkcs12', '-in', str(raw_path), '-nodes', '-passin', 'stdin']
    for flags in ([], ['-legacy']):
        r = run(cmd + flags, password.encode() + b'\n')
        if not r.returncode:
            break
    if r.returncode:
        raise Problem('Cannot open this P12. Check the password and certificate file.')
    keys = re.findall(rb'-----BEGIN (?:[A-Z]+ )?PRIVATE KEY-----.*?-----END (?:[A-Z]+ )?PRIVATE KEY-----', r.stdout, re.S)
    certs = re.findall(rb'-----BEGIN CERTIFICATE-----.*?-----END CERTIFICATE-----', r.stdout, re.S)
    if len(keys) != 1:
        raise Problem('Use a P12 that contains one signing identity and its private key.')
    pub = run([ssl, 'pkey', '-pubout'], keys[0])
    for crt in certs:
        cp = run([ssl, 'x509', '-pubkey', '-noout'], crt)
        if cp.returncode or pub.returncode or cp.stdout != pub.stdout:
            continue
        result = run([ssl, 'x509', '-noout', '-startdate', '-enddate'], crt)
        try:
            dates = [stamp(dt.datetime.strptime(x.split('=', 1)[1].strip(), '%b %d %H:%M:%S %Y GMT'))
                     for x in result.stdout.decode().strip().splitlines()]
            start, end = dates
        except (ValueError, IndexError):
            raise Problem('Unable to read the certificate dates.')
        if start > stamp(dt.datetime.now(dt.timezone.utc).replace(tzinfo=None)):
            raise Problem('Certificate is not valid yet. Check the time on your Mac.')
        return keys[0], crt, end, [item for item in certs if item != crt]
    raise Problem('No matching private key and certificate in the P12.')


def identity(folder, req, device):
    # Only a one-time, file-only export has no destination phone.
    if device is not None and not UDID.fullmatch(device):
        raise Problem('Choose a phone before saving this profile.')
    p12 = read_small(req['p12'], '.p12')
    profile = read_small(req['provision'], '.mobileprovision')
    doc = profile_data(profile)
    if device is not None and not profile_summary(doc,device).get('eligible'):
        raise Problem('The profile does not include this iPhone. Select its registered profile.')
    cert_file = folder / 'check.p12'
    cert_file.write_bytes(p12)
    try:
        key, pem, date, chain = certificate(cert_file, req['password'])
    finally:
        cert_file.unlink()
    der = base64.b64decode(b''.join(pem.splitlines()[1:-1]))
    if der not in doc['DeveloperCertificates']:
        raise Problem('This P12 and provisioning profile do not match.')
    expires = min(date, stamp(doc['ExpirationDate']))
    if expires <= stamp(dt.datetime.now(dt.timezone.utc).replace(tzinfo=None)):
        raise Problem('This certificate or profile has expired. Import a current pair.')
    (folder / 'profile.mobileprovision').write_bytes(profile)
    return dict(key=key, pem=pem, chain=chain, expires=expires, doc=doc, profile=profile,
                digest=hashlib.sha256(p12 + profile).hexdigest())


def package_preview(archive, root, info):
    """Only expose a small, declared app icon and the display name to the notch."""
    title = info.get('CFBundleDisplayName') or info.get('CFBundleName')
    preview = {'name': title[:90]} if isinstance(title, str) else {}
    try:
        primary = info.get('CFBundleIcons', {}).get('CFBundlePrimaryIcon', {})
        icons = primary.get('CFBundleIconFiles') or info.get('CFBundleIconFiles', [])
        if not isinstance(icons, list):
            return preview
        for icon in reversed(icons[-12:]):
            if not isinstance(icon, str) or '/' in icon:
                continue
            for suffix in ('@3x.png', '@2x.png', '.png', ''):
                try:
                    entry = archive.getinfo(root + icon + suffix)
                except KeyError:
                    continue
                if not 32 <= entry.file_size <= 512 * 1024:
                    continue
                data = archive.read(entry)
                if (data.startswith(b'\x89PNG\r\n\x1a\n') and data[12:16] == b'IHDR' and
                        0 < int.from_bytes(data[16:20], 'big') <= 1024 and
                        0 < int.from_bytes(data[20:24], 'big') <= 1024):
                    preview['icon'] = base64.b64encode(data).decode('ascii')
                    return preview
    except (AttributeError, OSError, ValueError, zipfile.BadZipFile):
        pass
    return preview


def inspect_ipa(path, signed_profile=None, show_preview=False, metadata=None):
    with zipfile.ZipFile(path) as z:
        seen = set()
        total = 0
        infos = []
        for item in z.infolist():
            name = item.filename.rstrip('/')
            parts = name.split('/')
            normalized = unicodedata.normalize('NFC', name).casefold()
            if (item.orig_filename != item.filename or '\\' in name or ':' in name or any(ord(c) < 32 for c in name) or
                    any(part in ('', '.', '..') for part in parts) or
                    normalized in seen or item.flag_bits & 1 or
                    stat.S_IFMT(item.external_attr >> 16) not in (0, stat.S_IFREG, stat.S_IFDIR)):
                raise Problem('Unsafe or duplicate IPA entry. Use an unmodified, trusted package.')
            seen.add(normalized)
            total += item.file_size
            if total > 16 * 1024 ** 3 or len(seen) > 180000:
                raise Problem('This IPA is too large to process safely.')
            if re.fullmatch(r'Payload/[^/]+\.app/Info\.plist', name):
                infos.append(item)
        if len(infos) != 1 or infos[0].file_size > 8 << 20:
            raise Problem('Select an IPA containing one iPhone app.')
        try:
            info = plistlib.loads(z.read(infos[0]))
            ident = info['CFBundleIdentifier']
            if not re.fullmatch(r'[a-zA-Z0-9.-]+', ident):
                raise ValueError()
            root = infos[0].filename[:-len('Info.plist')]
            executable = info['CFBundleExecutable']
            if '/' in executable or z.getinfo(root + executable).file_size == 0:
                raise ValueError()
        except Exception:
            raise Problem('IPA has an invalid app identifier, executable or Info.plist.')
        if metadata is not None:
            metadata.update(name=str(info.get('CFBundleDisplayName') or info.get('CFBundleName') or '')[:128],
                            version=str(info.get('CFBundleShortVersionString', ''))[:64],
                            build=str(info.get('CFBundleVersion', ''))[:64],
                            minimumOS=str(info.get('MinimumOSVersion', ''))[:32],
                            extensions=sum(bool(re.fullmatch(r'Payload/[^/]+\.app/(?:PlugIns|Extensions)/[^/]+\.appex/Info\.plist', n.filename)) for n in z.infolist()),
                            root=root)
        if show_preview:
            emit('status', text='Checking package', preview=package_preview(z, root, info))
        if signed_profile is not None:
            try:
                p = z.getinfo(root + 'embedded.mobileprovision')
                if (p.file_size != len(signed_profile) or z.read(p) != signed_profile or
                        z.getinfo(root + '_CodeSignature/CodeResources').file_size == 0):
                    raise ValueError()
            except (ValueError, KeyError):
                raise Problem('Signed IPA failed the embedded profile or signature check.')
        return ident, total


def sign(folder, auth, input_path, edits=None):
    # zsign accepts a password only via argv. Rewrap with a one-use random
    # password. Neither the original password nor unencrypted key goes to disk.
    ssl = tool('openssl')
    nonce = secrets.token_hex(32)
    cert = folder / 'cert.pem'
    # Preserve the issuer chain carried by this P12 for the temporary signing copy.
    cert.write_bytes(b'\n'.join([auth['pem'], *auth.get('chain', [])]) + b'\n')
    sealed = folder / 'temporary.p12'
    rd, wr = os.pipe()
    try:
        os.write(wr, (nonce + '\n').encode())
        os.close(wr)
        result = run([ssl, 'pkcs12', '-export', '-in', str(cert), '-inkey', '/dev/stdin',
                      '-passout', 'fd:' + str(rd), '-out', str(sealed)],
                     auth['key'] + b'\n', pass_fds=(rd,))
    finally:
        os.close(rd)
    if result.returncode:
        raise Problem('Could not prepare the signing key. Check your Homebrew OpenSSL installation.')
    out = folder / 'signed.ipa'
    try:
        cmd = [tool('zsign'), '-f', '-k', str(sealed), '-p', nonce,
               '-m', str(folder / 'profile.mobileprovision'), '-o', str(out), '-z', '1', str(input_path)]
        for field, option in [('bundle','-b'), ('name','-n'), ('icon','-I')]:
            if edits and field in edits:
                cmd[-1:-1] = [option, edits[field]]
        env = dict(os.environ, TMPDIR=str(folder), HOME=str(folder))
        result = run(cmd, timeout=1200, cwd=str(folder), env=env)
        if result.returncode or not out.is_file():
            raise Problem('Signing failed. Check the app ID, extensions and available disk space.')
    finally:
        sealed.unlink(missing_ok=True)
    return out


def install(path, device):
    uid, link = target(device)
    cmd = [tool('ideviceinstaller'), '-u', uid]
    if link == 'Wi-Fi':
        cmd.append('-n')
    cmd += ['install', str(path)]
    emit('status', text='Sending over ' + link)
    # A terminal keeps the installer line-buffered while the phone sends
    # progress callbacks. No inputs are sent through this terminal.
    master, slave = os.openpty()
    try:
        proc = sp.Popen(cmd, stdout=slave, stderr=slave, stdin=sp.DEVNULL)
    except BaseException:
        os.close(master)
        raise
    finally:
        os.close(slave)
    timer = threading.Timer(1200, proc.kill)
    timer.daemon = True
    timer.start()
    tail = b''
    previous = -1
    error = False
    completed = False
    try:
        while True:
            try:
                chunk = os.read(master, 2048)
            except OSError as err:
                if err.errno == errno.EIO:
                    break
                raise
            if not chunk:
                break
            tail = (tail + chunk)[-8192:]
            error |= bool(re.search(rb'(?i)ERROR:|install(?:ation)? failed', tail))
            completed |= bool(re.search(rb'(?i)(?:install|upgrade):\s*complete\b', tail))
            for n in re.findall(rb'(\d{1,3})%', tail):
                value = min(int(n), 99)
                if value > previous:
                    emit('status', text='Installing', percent=value)
                    previous = value
        rc = proc.wait()
    finally:
        timer.cancel()
        if proc.poll() is None:
            proc.kill()
            proc.wait()
        os.close(master)
    if rc or error or not completed:
        if b'0xe800801' in tail.lower() or b'VerificationFailed' in tail:
            raise Problem('iOS rejected the signature. Check for revocation, profile or entitlement issues.')
        if b'Locked' in tail or b'PasswordProtected' in tail:
            raise Problem('Unlock your iPhone and try again.')
        if b'0xe8008029' in tail.lower() or b'ApplicationIdentifierEntitlementMismatch' in tail:
            raise Problem('An existing copy belongs to another signing identity. No apps were removed.')
        raise Problem('No install confirmation. Check your phone, USB pairing, Developer Mode and Wi-Fi.')
    return link


def export_copy(signed, original):
    # Create the entire file privately before making it visible. Hard linking
    # within one directory never overwrites an existing file or symlink.
    try:
        with tempfile.NamedTemporaryFile(dir=original.parent, prefix='.dropdeck-') as temp:
            with signed.open('rb') as source:
                shutil.copyfileobj(source, temp)
            temp.flush()
            os.fsync(temp.fileno())
            for n in range(1, 1001):
                suffix = '' if n == 1 else f'-{n}'
                output = original.with_name(original.stem + '-signed' + suffix + '.ipa')
                try:
                    os.link(temp.name, output)
                    return str(output)
                except FileExistsError:
                    continue
        raise Problem('Too many signed copies here. Choose another folder for the IPA.')
    except OSError as err:
        if err.errno == errno.ENOSPC:
            raise Problem('Free some disk space to save the signed IPA.')
        raise Problem('Cannot save beside this IPA. Move it to a writable folder on your Mac.')



def bt_connection(address):
    # Never infer pairing from a generic device name or from the Mac's radio.
    def normalized(value):
        return re.sub('[:-]', '', str(value)).lower()
    key = normalized(address)
    if not re.fullmatch('[0-9a-f]{12}', key) or key == '000000000000':
        return 'Unknown'
    try:
        report = run(['/usr/sbin/system_profiler','SPBluetoothDataType','-json'], timeout=4)
        for data in json.loads(report.stdout).get('SPBluetoothDataType', []):
            for group, label in [('device_connected','Connected'),('device_not_connected','Disconnected')]:
                for row in data.get(group, []):
                    if any(normalized(v.get('device_address')) == key for v in row.values()):
                        return label
    except (Problem, ValueError, TypeError, AttributeError):
        pass
    return 'Unknown'


def phone_info(req):
    routes = {}
    uid = req.get('device','').lower()
    item = ids(routes).get(uid)
    if not item:
        raise Problem('This phone is offline. Reconnect it or choose a different iPhone.')
    device, link = item
    data = dict(link=link, routes=routes[uid], bluetooth='Unknown')
    flags = ['-u',device] + (['-n'] if link=='Wi-Fi' else [])
    def read(domain=None):
        try:
            cmd = [tool('ideviceinfo'), *flags] + (['-q',domain] if domain else []) + ['-x']
            result = run(cmd, timeout=5)
            doc = plistlib.loads(result.stdout) if not result.returncode else {}
            return doc if isinstance(doc,dict) else {}
        except (Problem, ValueError, plistlib.InvalidFileException):
            return {}
    # Return only fields needed by the signing tab.
    with ThreadPoolExecutor(max_workers=3) as pool:
        base, battery, drive = pool.map(read, [None,'com.apple.mobile.battery','com.apple.disk_usage'])
    for src, dst in [('ProductType','model'),('ProductVersion','os'),('DeviceName','name')]:
        if base.get(src):
            data[dst] = str(base[src])[:64]
    for src,dst in [('TotalDataAvailable','available'),('TotalDataCapacity','capacity')]:
        if isinstance(drive.get(src),int) and drive[src]>=0:
            data[dst] = drive[src]
    level = battery_percent(battery.get('BatteryCurrentCapacity'))
    if level is not None:
        data.update(percent=level,charging=battery.get('BatteryIsCharging') is True)
    if req.get('details'):
        data['bluetooth'] = bt_connection(base.get('BluetoothAddress'))
        bundle = req.get('bundle','')
        if re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9.-]{0,254}',bundle):
            try:
                result=run([tool('ideviceinstaller'),*flags,'list','--user','-b',bundle,'--xml'],timeout=7)
                items=plistlib.loads(result.stdout) if not result.returncode else None
                if isinstance(items,list) and all(isinstance(x,dict) and 'CFBundleIdentifier' in x for x in items):
                    match=next((a for a in items if a['CFBundleIdentifier']==bundle),None)
                    data['installed'] = match is not None
                    if match:
                        data['installedVersion']=str(match.get('CFBundleShortVersionString',''))[:40]
            except (Problem, ValueError, plistlib.InvalidFileException):
                pass
    return data


def profile_summary(doc, device):
    allowed = doc['Entitlements']['application-identifier'].partition('.')[2]
    info = dict(team=str(doc.get('TeamName',''))[:90], allowed=allowed, expires=stamp(doc['ExpirationDate']))
    if device:
        info['eligible'] = doc.get('ProvisionsAllDevices') is True or device.lower() in {
            x.lower() for x in doc.get('ProvisionedDevices', []) if isinstance(x,str)}
    return info


def embedded_profile(path):
    with zipfile.ZipFile(path) as z:
        files=[entry for entry in z.infolist() if re.fullmatch(r'Payload/[^/]+\.app/embedded\.mobileprovision',entry.filename)]
        if len(files)!=1 or not 0<files[0].file_size<=12<<20:
            raise Problem('The signed IPA is missing its provisioning profile.')
        return z.read(files[0])


def digest_file(path):
    h=hashlib.sha256()
    with path.open('rb') as stream:
        for chunk in iter(lambda:stream.read(1024*1024),b''):
            h.update(chunk)
    return h.hexdigest()


def signed_transfer(req):
    # Send the reviewed export as-is. Do not use the signing identity again.
    device = req.get('device','')
    target(device)
    src = Path(req['ipa'])
    if src.suffix.lower()!='.ipa' or not src.is_file():
        raise Problem('The signed IPA was moved or deleted. Sign another copy.')
    if req.get('expires',0) <= int(dt.datetime.now(dt.timezone.utc).timestamp()):
        raise Problem('The signing certificate or profile expired. Sign again.')
    with tempfile.TemporaryDirectory(prefix='dropdeck-transfer-') as tmp:
        copy_path=Path(tmp)/'signed.ipa'
        if src.stat().st_size+MIN_FREE>shutil.disk_usage(tmp).free:
            raise Problem('Free some space on this Mac before installing.')
        emit('status',text='Verifying signed IPA')
        shutil.copyfile(src,copy_path)
        if digest_file(copy_path)!=req.get('fingerprint'):
            raise Problem('Signed file changed. Sign again before installing.')
        raw=embedded_profile(copy_path)
        ident,_=inspect_ipa(copy_path,raw)
        if ident!=req.get('expectedBundle'):
            raise Problem('The signed app ID changed. Sign again.')
        profile=profile_summary(profile_data(raw),device)
        if not profile.get('eligible'):
            raise Problem('This profile does not include the selected phone. Change phones or sign again.')
        if profile['expires']<=int(dt.datetime.now(dt.timezone.utc).timestamp()):
            raise Problem('The provisioning profile expired. Sign again.')
        link=install(copy_path,device)
        return dict(bundle=ident,device=device,link=link)


def app_edits(options,folder):
    if not isinstance(options,dict) or set(options)-{'bundle','name','version','build','icon'}:
        raise Problem('Choose supported app details.')
    changes={}
    for key,value in options.items():
        if not isinstance(value,str) or not value.strip() or any(ord(c)<32 for c in value):
            raise Problem('Provide a valid value for '+key+'.')
        value=value.strip()
        if key=='bundle' and (len(value)>255 or not re.fullmatch(r'[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+',value)):
            raise Problem('Use an app ID such as com.example.app.')
        if key=='name' and (len(value)>80 or '/' in value or '\\' in value):
            raise Problem('Use a shorter app name without slashes.')
        if key in ('version','build') and not re.fullmatch(r'[0-9]{1,9}(?:\.[0-9]{1,9}){0,2}',value):
            raise Problem('Use one to three numeric parts for the '+key+'.')
        if key=='icon':
            png=read_small(value,'.png')
            if (png[:8]!=b'\x89PNG\r\n\x1a\n' or png[12:16]!=b'IHDR' or png[16:20]!=png[20:24] or
                    not 1<=int.from_bytes(png[16:20],'big')<=4096):
                raise Problem('Choose a square PNG up to 4096 pixels.')
            dst=folder/'custom.png'
            dst.write_bytes(png)
            value=str(dst)
        changes[key]=value
    return changes


def rewrite_versions(src, root, edits):
    # The signer's version option changes both keys together. Keep them independent.
    if not any(k in edits for k in ('version','build')):
        return
    temp=src.with_name('versioned.ipa')
    with zipfile.ZipFile(src) as z, zipfile.ZipFile(temp,'w',allowZip64=True) as dest:
        for entry in z.infolist():
            if entry.filename==root+'Info.plist':
                raw=z.read(entry)
                info=plistlib.loads(raw)
                for field,key in [('version','CFBundleShortVersionString'),('build','CFBundleVersion')]:
                    if field in edits:
                        info[key]=edits[field]
                kind=plistlib.FMT_BINARY if raw.startswith(b'bplist') else plistlib.FMT_XML
                dest.writestr(copy.copy(entry),plistlib.dumps(info,fmt=kind))
            else:
                with z.open(entry) as source,dest.open(copy.copy(entry),'w') as target_file:
                    shutil.copyfileobj(source,target_file,1024*1024)
    temp.replace(src)


def execute(req):
    action = req['action']
    if action == 'inspect':
        path = Path(req['ipa'])
        if path.suffix.lower() != '.ipa' or not path.is_file():
            raise Problem('Choose one local IPA file.')
        meta = {}
        bundle, size = inspect_ipa(path, show_preview=True, metadata=meta)
        meta.pop('root')
        return dict(bundle=bundle, size=size, bytes=path.stat().st_size, **meta)
    if action == 'phoneInfo':
        return phone_info(req)
    if action == 'signedTransfer':
        return signed_transfer(req)
    if action == 'profileInfo':
        raw = embedded_profile(Path(req['ipa'])) if 'ipa' in req else read_small(req['provision'],'.mobileprovision')
        return profile_summary(profile_data(raw),req.get('device',''))
    if action == 'devices':
        return dict(devices=discover())
    if action == 'batteries':
        return batteries(req)
    if action not in ('validate', 'install', 'export'):
        raise Problem('Unknown action.')
    one_time = action == 'export' and 'device' not in req and 'digest' not in req
    device = None if one_time else req.get('device')
    if not one_time and not device:
        raise Problem('Select your iPhone first.')
    with tempfile.TemporaryDirectory(prefix='dropdeck-') as tmp:
        folder = Path(tmp)
        emit('status', text='Checking identity')
        auth = identity(folder, req, device)
        if action == 'validate':
            return dict(expires=auth['expires'], digest=auth['digest'])
        if not one_time and req.get('digest') != auth['digest']:
            raise Problem('Saved identity changed. Import the files again.')
        if action == 'install':
            target(device)
        emit('status', text='Checking app')
        original = Path(req['ipa'])
        if original.suffix.lower() != '.ipa' or not original.is_file():
            raise Problem('Drop one local IPA file.')
        if original.stat().st_size + MIN_FREE > shutil.disk_usage(tmp).free:
            raise Problem('Free some disk space on your Mac.')
        src = folder / 'input.ipa'
        shutil.copyfile(original, src)
        original_meta = {}
        ident, size = inspect_ipa(src, show_preview=True, metadata=original_meta)
        if req.get('expectedBundle') and ident != req['expectedBundle']:
            raise Problem('The app changed after review. Choose the IPA again.')
        if size * 2 + MIN_FREE > shutil.disk_usage(tmp).free:
            raise Problem('Free more space on your Mac to sign this app.')
        edits=app_edits(req.get('edits',{}),folder)
        ident=edits.get('bundle',ident)
        if any(k in edits for k in ('version','build')):
            emit('status',text='Updating app details')
            rewrite_versions(src,original_meta['root'],edits)
        allowed = auth['doc']['Entitlements']['application-identifier'].partition('.')[2]
        if not allowed or ('*' in allowed and
                           not (allowed.endswith('*') and ident.startswith(allowed[:-1]))):
            raise Problem('Profile does not cover ' + ident + '. Choose a matching or wildcard profile.')
        # The original app ID remains the default. iOS checks profile and entitlement compatibility.
        emit('status', text='Signing ' + ident)
        out = sign(folder, auth, src, edits)
        emit('status', text='Verifying package')
        written = {}
        if inspect_ipa(out, auth['profile'], metadata=written)[0] != ident:
            raise Problem('App identity changed during signing. Stopped.')
        if action == 'export':
            emit('status', text='Saving signed copy')
            for field in ('name','version','build'):
                if field in edits and edits[field]!=written[field]:
                    raise Problem('The signer did not apply the requested '+field+'.')
            summary=profile_summary(auth['doc'],req.get('destination',''))
            summary['expires']=auth['expires']
            fingerprint=digest_file(out)
            return dict(bundle=ident, output=export_copy(out, original), fingerprint=fingerprint,
                        bytes=out.stat().st_size, profile=summary)
        link = install(out, device)
        return dict(bundle=ident, link=link)


def password_hint(contents, named):
    # Accept password.txt, a single text file, or a labeled line in a readme.
    try:
        text = contents.decode('utf-16' if contents.startswith((b'\xff\xfe',b'\xfe\xff')) else 'utf-8-sig')
    except UnicodeError:
        return None
    if '\x00' in text:
        return None
    lines = [line for line in text.splitlines() if line.strip()]
    for index,line in enumerate(lines):
        match = re.match(r'(?i)^\s*(?:(?:p12|certificate|cert|signing)\s+)?(?:password|passcode|passphrase|pass|pwd|pw|密码)\s*[:=：]\s*(.*)$',line)
        if match:
            return (match.group(1) or (lines[index+1] if index+1<len(lines) else '')).strip()
    if len(lines)==1 and named:
        return lines[0]
    return None


def read_identity_zip(path):
    path=Path(path)
    if path.suffix.lower()!='.zip' or not path.is_file() or not 0<path.stat().st_size<=32<<20:
        raise Problem('Choose a certificate ZIP up to 32 MB.')
    try:
        with zipfile.ZipFile(path) as z:
            if len(z.infolist())>160:
                raise Problem('Choose a smaller ZIP containing one signing identity.')
            certs,profiles,notes=[],[],[]
            for entry in z.infolist():
                parts=entry.filename.rstrip('/').split('/')
                if (entry.orig_filename!=entry.filename or any(x in ('','.','..') for x in parts)
                        or '\\' in entry.filename or ':' in entry.filename
                        or stat.S_IFMT(entry.external_attr>>16) not in (0,stat.S_IFREG,stat.S_IFDIR)):
                    raise Problem('Unsafe certificate ZIP. Choose a plain folder of signing files.')
                if entry.is_dir() or any(s.startswith('.') or s=='__MACOSX' for s in parts):
                    continue
                name=parts[-1].casefold()
                if name.endswith(('.p12','.pfx')):
                    certs.append(entry)
                elif name.endswith(('.mobileprovision','.provisionprofile')):
                    profiles.append(entry)
                elif name.endswith('.txt') or name in ('password','pass','pwd','pw','passphrase'):
                    notes.append(entry)
            if len(certs)!=1:
                raise Problem('Choose a ZIP with exactly one P12 certificate.')
            if len(profiles)>1:
                raise Problem('This ZIP has multiple profiles. Choose one profile with the P12.')
            def read(entry,limit):
                if entry.flag_bits & 1:
                    raise Problem('Unzip this encrypted archive first. The P12 itself may use a password.')
                if entry.file_size>limit:
                    raise Problem('A signing file in this ZIP is too large.')
                with z.open(entry) as f:
                    raw=f.read(limit+1)
                if len(raw)>limit or len(raw)!=entry.file_size:
                    raise Problem('The certificate ZIP is incomplete.')
                return raw
            data={'p12':read(certs[0],12<<20)}
            if not data['p12']:
                raise Problem('The P12 in this ZIP is empty.')
            if profiles:
                data['profile']=read(profiles[0],12<<20)
                profile_data(data['profile'])
            hints=set()
            for entry in notes:
                if entry.file_size>8192: continue
                named=len(notes)==1 or bool(re.search('pass|pwd|pw|密码',Path(entry.filename).stem,re.I))
                value=password_hint(read(entry,8192),named)
                if value is not None and len(value)<=1024:
                    hints.add(value)
    except (zipfile.BadZipFile,NotImplementedError,RuntimeError,EOFError,ValueError):
        raise Problem('Could not read this ZIP. Choose an unencrypted certificate archive.')
    # Use only an explicit, unambiguous supplied password. No guessing.
    if len(hints)==1:
        supplied=hints.pop()
        with tempfile.TemporaryDirectory(prefix='dropdeck-check-') as folder:
            p=Path(folder)/'check.p12'
            p.write_bytes(data['p12'])
            try:
                certificate(p,supplied)
            except Problem:
                data['note']='The included password did not open this P12. Enter it manually.'
            else:
                data['password']=supplied
    else:
        data['note']='Enter the P12 password if needed.'
    if not profiles:
        data['note']='Choose a provisioning profile.' + (' '+data.get('note','') if 'note' in data else '')
    return data


def read_zip_pipe():
    # Binary response on a private pipe only. Never emit identity data as a progress event.
    if sys.stdout.isatty() or not stat.S_ISFIFO(os.fstat(1).st_mode):
        return 1
    os.umask(0o077)
    try:
        response=read_identity_zip(json.load(sys.stdin)['path'])
    except Problem as error:
        response={'error':str(error)}
    except Exception:
        response={'error':'Could not read the certificate archive.'}
    sys.stdout.buffer.write(plistlib.dumps(response,fmt=plistlib.FMT_BINARY))
    return 0



def main():
    os.umask(0o077)
    os.environ['LC_ALL'] = 'C'
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(1))
    try:
        req = json.load(sys.stdin)
        emit('done', **execute(req))
        return 0
    except Problem as e:
        problem = str(e)
    except (zipfile.BadZipFile, zipfile.LargeZipFile, NotImplementedError):
        problem = 'This IPA is corrupt or uses an unsupported archive format.'
    except PermissionError:
        problem = 'File access denied. Choose a readable local file on your Mac.'
    except OSError:
        problem = 'File or tool unavailable. Check free space, files and device pairing.'
    except Exception:
        problem = 'Unexpected data from a file or tool. Check your setup and retry.'
    emit('failure', text=problem)
    return 1


if __name__ == '__main__':
    sys.exit(read_zip_pipe() if sys.argv[1:]==['--identity-zip'] else main())
