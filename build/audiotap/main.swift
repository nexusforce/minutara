// minutara-audiotap — records what the Mac plays (every app) for Minutara.
//
// Minutara records your side of a call from the microphone. "Their side" is
// whatever your Mac plays, which macOS 14.2+ lets an app record through a
// Core Audio process tap (the permission is "System Audio Recording Only",
// not screen recording). This helper creates a private tap of all system
// audio, mixes it to mono and writes it to stdout as 16-bit samples, after
// one JSON line saying the sample rate:
//
//   {"rate": 48000, "channels": 1, "format": "s16le", "source": "MacBook Pro Speakers"}
//
// It stops when it gets SIGTERM/SIGINT or when Minutara closes its stdin,
// and the tap disappears with it. `--check` creates the tap, prints the
// header and exits (Minutara's `doctor` uses it). `--mic-users` and
// `--watch-mic` list the apps using a microphone, for meeting detection.
//
// Build: swiftc -O -target arm64-apple-macos14.2 build/audiotap/main.swift -o build/minutara-audiotap

import AudioToolbox
import CoreAudio
import Foundation

signal(SIGPIPE, SIG_IGN)

func fail(_ message: String, _ code: Int32 = 1) -> Never {
    FileHandle.standardError.write((message + "\n").data(using: .utf8)!)
    exit(code)
}

func writeAll(_ data: Data) {
    data.withUnsafeBytes { (raw: UnsafeRawBufferPointer) in
        guard var p = raw.baseAddress else { return }
        var left = raw.count
        while left > 0 {
            let n = write(1, p, left)
            if n <= 0 { exit(0) }   // Minutara went away
            p += n
            left -= n
        }
    }
}

func address(_ selector: AudioObjectPropertySelector) -> AudioObjectPropertyAddress {
    AudioObjectPropertyAddress(mSelector: selector, mScope: kAudioObjectPropertyScopeGlobal,
                               mElement: kAudioObjectPropertyElementMain)
}

func stringProperty(_ object: AudioObjectID, _ selector: AudioObjectPropertySelector) -> String? {
    var addr = address(selector)
    var value: Unmanaged<CFString>?
    var size = UInt32(MemoryLayout<Unmanaged<CFString>?>.size)
    let status = AudioObjectGetPropertyData(object, &addr, 0, nil, &size, &value)
    guard status == noErr, let v = value else { return nil }
    return v.takeRetainedValue() as String
}

// --- which apps are using a microphone (meeting detection) -------------------
//
// Core Audio keeps a list of the processes using audio (macOS 14+), and for
// each one whether it's recording from an input right now. This is what
// tells Minutara that Zoom or Teams just picked up the mic. Nothing is
// recorded and no permission is needed: it's only the list.
//
//   --mic-users   print the list once, as JSON, and exit
//   --watch-mic   print it now and again each time it changes, until stdin closes

func micUsers() -> [[String: Any]] {
    let system = AudioObjectID(kAudioObjectSystemObject)
    var addr = address(kAudioHardwarePropertyProcessObjectList)
    var size: UInt32 = 0
    guard AudioObjectGetPropertyDataSize(system, &addr, 0, nil, &size) == noErr, size > 0 else { return [] }
    var ids = [AudioObjectID](repeating: 0, count: Int(size) / MemoryLayout<AudioObjectID>.size)
    guard AudioObjectGetPropertyData(system, &addr, 0, nil, &size, &ids) == noErr else { return [] }
    let me = getpid(), parent = getppid()
    var out: [[String: Any]] = []
    for id in ids {
        var running: UInt32 = 0
        var n = UInt32(MemoryLayout<UInt32>.size)
        var a = address(kAudioProcessPropertyIsRunningInput)
        guard AudioObjectGetPropertyData(id, &a, 0, nil, &n, &running) == noErr, running != 0 else { continue }
        var pid: pid_t = 0
        n = UInt32(MemoryLayout<pid_t>.size)
        a = address(kAudioProcessPropertyPID)
        guard AudioObjectGetPropertyData(id, &a, 0, nil, &n, &pid) == noErr, pid != me, pid != parent else { continue }
        var buf = [CChar](repeating: 0, count: 4096)
        let path = proc_pidpath(pid, &buf, UInt32(buf.count)) > 0 ? String(cString: buf) : ""
        out.append(["pid": Int(pid), "bundle": stringProperty(id, kAudioProcessPropertyBundleID) ?? "",
                    "path": path])
    }
    return out
}

func micUsersLine() -> String {
    let list = micUsers().sorted { ($0["pid"] as? Int ?? 0) < ($1["pid"] as? Int ?? 0) }
    let data = (try? JSONSerialization.data(withJSONObject: list, options: [.sortedKeys])) ?? Data("[]".utf8)
    return String(decoding: data, as: UTF8.self) + "\n"
}

if CommandLine.arguments.contains("--mic-users") {
    writeAll(Data(micUsersLine().utf8))
    exit(0)
}

if CommandLine.arguments.contains("--watch-mic") {
    DispatchQueue.global().async {
        var byte: UInt8 = 0
        while read(0, &byte, 1) > 0 {}
        exit(0)   // Minutara closed our stdin, or quit
    }
    var last = ""
    while true {
        let line = micUsersLine()
        if line != last {
            writeAll(Data(line.utf8))
            last = line
        }
        Thread.sleep(forTimeInterval: 1.0)
    }
}

let checkOnly = CommandLine.arguments.contains("--check")

// The output device the tap follows (used as the aggregate's clock).
var outputDevice = AudioObjectID(kAudioObjectUnknown)
var addr = address(kAudioHardwarePropertyDefaultOutputDevice)
var size = UInt32(MemoryLayout<AudioObjectID>.size)
var status = AudioObjectGetPropertyData(AudioObjectID(kAudioObjectSystemObject), &addr, 0, nil, &size, &outputDevice)
guard status == noErr, outputDevice != kAudioObjectUnknown else { fail("no audio output device (\(status))", 2) }
guard let outputUID = stringProperty(outputDevice, kAudioDevicePropertyDeviceUID) else {
    fail("couldn't read the output device's id", 2)
}
let outputName = stringProperty(outputDevice, kAudioObjectPropertyName) ?? "system audio"

// A private tap of everything the Mac plays, mixed to stereo, not muted.
let description = CATapDescription(stereoGlobalTapButExcludeProcesses: [])
description.uuid = UUID()
description.name = "Minutara"
description.isPrivate = true
description.muteBehavior = .unmuted
var tapID = AudioObjectID(kAudioObjectUnknown)
status = AudioHardwareCreateProcessTap(description, &tapID)
guard status == noErr, tapID != kAudioObjectUnknown else {
    fail("couldn't create the system audio tap (\(status)); allow Minutara under System Settings → "
         + "Privacy & Security → Screen & System Audio Recording", 3)
}

// The tap is read through a private aggregate device that contains it.
let aggregate: [String: Any] = [
    kAudioAggregateDeviceNameKey: "Minutara system audio",
    kAudioAggregateDeviceUIDKey: UUID().uuidString,
    kAudioAggregateDeviceMainSubDeviceKey: outputUID,
    kAudioAggregateDeviceIsPrivateKey: true,
    kAudioAggregateDeviceIsStackedKey: false,
    kAudioAggregateDeviceTapAutoStartKey: true,
    kAudioAggregateDeviceSubDeviceListKey: [[kAudioSubDeviceUIDKey: outputUID]],
    kAudioAggregateDeviceTapListKey: [[kAudioSubTapDriftCompensationKey: true,
                                       kAudioSubTapUIDKey: description.uuid.uuidString]],
]
var aggregateID = AudioObjectID(kAudioObjectUnknown)
status = AudioHardwareCreateAggregateDevice(aggregate as CFDictionary, &aggregateID)
guard status == noErr else {
    AudioHardwareDestroyProcessTap(tapID)
    fail("couldn't create the capture device (\(status))", 4)
}

func cleanUp() {
    AudioHardwareDestroyAggregateDevice(aggregateID)
    AudioHardwareDestroyProcessTap(tapID)
}

// What the tap delivers (normally 32-bit float, 2 channels, at the output's rate).
var format = AudioStreamBasicDescription()
addr = address(kAudioTapPropertyFormat)
size = UInt32(MemoryLayout<AudioStreamBasicDescription>.size)
status = AudioObjectGetPropertyData(tapID, &addr, 0, nil, &size, &format)
guard status == noErr, format.mSampleRate > 0 else { cleanUp(); fail("couldn't read the tap's format (\(status))", 5) }
guard format.mFormatFlags & kAudioFormatFlagIsFloat != 0, format.mBitsPerChannel == 32 else {
    cleanUp()
    fail("unexpected tap format (flags \(format.mFormatFlags), \(format.mBitsPerChannel) bits)", 5)
}
let channels = max(Int(format.mChannelsPerFrame), 1)
let nonInterleaved = format.mFormatFlags & kAudioFormatFlagIsNonInterleaved != 0
let rate = Int(format.mSampleRate.rounded())

let safeName = outputName.replacingOccurrences(of: "\\", with: "").replacingOccurrences(of: "\"", with: "'")
writeAll(("{\"rate\": \(rate), \"channels\": 1, \"format\": \"s16le\", \"source\": \"\(safeName)\"}\n")
    .data(using: .utf8)!)
if checkOnly {
    cleanUp()
    exit(0)
}

// Each block from the tap: mix to mono, convert to 16-bit, write out in order.
let writer = DispatchQueue(label: "minutara.audiotap.write")
var procID: AudioDeviceIOProcID?
status = AudioDeviceCreateIOProcIDWithBlock(&procID, aggregateID, nil) { _, input, _, _, _ in
    let buffers = UnsafeMutableAudioBufferListPointer(UnsafeMutablePointer(mutating: input))
    guard buffers.count > 0 else { return }
    var mono: [Int16]
    if nonInterleaved {
        let frames = Int(buffers[0].mDataByteSize) / MemoryLayout<Float>.size
        var sum = [Float](repeating: 0, count: frames)
        var used = 0
        for b in buffers {
            guard let p = b.mData?.assumingMemoryBound(to: Float.self) else { continue }
            let n = min(frames, Int(b.mDataByteSize) / MemoryLayout<Float>.size)
            for i in 0..<n { sum[i] += p[i] }
            used += 1
        }
        let scale = 1 / Float(max(used, 1))
        mono = sum.map { Int16(max(-1, min(1, $0 * scale)) * 32767) }
    } else {
        guard let p = buffers[0].mData?.assumingMemoryBound(to: Float.self) else { return }
        let frames = Int(buffers[0].mDataByteSize) / MemoryLayout<Float>.size / channels
        mono = [Int16](repeating: 0, count: frames)
        for f in 0..<frames {
            var s: Float = 0
            for c in 0..<channels { s += p[f * channels + c] }
            mono[f] = Int16(max(-1, min(1, s / Float(channels))) * 32767)
        }
    }
    let data = mono.withUnsafeBufferPointer { Data(buffer: $0) }
    writer.async { writeAll(data) }
}
guard status == noErr, let proc = procID else { cleanUp(); fail("couldn't start reading the tap (\(status))", 6) }
status = AudioDeviceStart(aggregateID, proc)
guard status == noErr else {
    AudioDeviceDestroyIOProcID(aggregateID, proc)
    cleanUp()
    fail("couldn't start the capture device (\(status))", 7)
}

func stop() -> Never {
    AudioDeviceStop(aggregateID, proc)
    AudioDeviceDestroyIOProcID(aggregateID, proc)
    cleanUp()
    exit(0)
}

// Stop on a signal, or when Minutara closes our stdin (or quits).
signal(SIGTERM, SIG_IGN)
signal(SIGINT, SIG_IGN)
let onTerm = DispatchSource.makeSignalSource(signal: SIGTERM, queue: .main)
onTerm.setEventHandler { stop() }
onTerm.resume()
let onInt = DispatchSource.makeSignalSource(signal: SIGINT, queue: .main)
onInt.setEventHandler { stop() }
onInt.resume()
DispatchQueue.global().async {
    var byte: UInt8 = 0
    while read(0, &byte, 1) > 0 {}
    DispatchQueue.main.async { stop() }
}
dispatchMain()
