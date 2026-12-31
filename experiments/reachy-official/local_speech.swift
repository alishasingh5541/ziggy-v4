// Synthesize only to memory. Reachy's local stream owns playback and barge-in.
// One JSON request per line. Reply with byte count followed by mono 16 kHz PCM.
import Foundation
import AVFoundation

struct Request: Decodable {
    let name: String
    let language: String
    let text: String
    // A multiple of the normal rate. Missing means normal.
    let rate: Float?
}

func pcm16(_ audio: Data, _ format: AVAudioFormat) -> Data? {
    let n = AVAudioFrameCount(audio.count / Int(format.streamDescription.pointee.mBytesPerFrame))
    guard n > 0, format.channelCount == 1,
          let src = AVAudioPCMBuffer(pcmFormat: format, frameCapacity: n),
          let dest = AVAudioFormat(commonFormat: .pcmFormatInt16, sampleRate: 16000,
                                   channels: 1, interleaved: false),
          let converter = AVAudioConverter(from: format, to: dest),
          let output = AVAudioPCMBuffer(pcmFormat: dest, frameCapacity:
                  AVAudioFrameCount(Double(n)*16000.0/format.sampleRate) + 1024)
    else { return nil }
    src.frameLength = n
    audio.copyBytes(to: src.mutableAudioBufferList.pointee.mBuffers.mData!
        .assumingMemoryBound(to: UInt8.self), count: audio.count)
    var supplied = false
    var error: NSError?
    let status = converter.convert(to: output, error: &error) { _, state in
        if supplied {
            state.pointee = .endOfStream
            return nil
        }
        supplied = true
        state.pointee = .haveData
        return src
    }
    guard status != .error, error == nil, let samples = output.int16ChannelData else { return nil }
    return Data(bytes: samples[0], count: Int(output.frameLength)*2)
}

func send(_ data: Data) {
    var count = UInt32(data.count).littleEndian
    let stdout = FileHandle.standardOutput
    withUnsafeBytes(of: &count) { stdout.write(Data($0)) }
    stdout.write(data)
}

let synth = AVSpeechSynthesizer()
let voices = AVSpeechSynthesisVoice.speechVoices()
func receiveNext() {
    guard let line=readLine() else { exit(0) }
    guard let req=try? JSONDecoder().decode(Request.self, from: Data(line.utf8)),
          let voice=voices.first(where: { $0.name == req.name && $0.language == req.language })
    else {
        send(Data())
        DispatchQueue.main.async { receiveNext() }
        return
    }
    let utterance = AVSpeechUtterance(string: req.text)
    utterance.voice = voice
    utterance.rate = min(AVSpeechUtteranceMaximumSpeechRate, max(AVSpeechUtteranceMinimumSpeechRate,
                         AVSpeechUtteranceDefaultSpeechRate * (req.rate ?? 1)))
    var audio = Data()
    var format: AVAudioFormat?
    var finished = false
    synth.write(utterance) { buffer in
        guard !finished, let part=buffer as? AVAudioPCMBuffer else { return }
        if part.frameLength == 0 {
            finished = true
            send(format.flatMap { pcm16(audio, $0) } ?? Data())
            DispatchQueue.main.async { receiveNext() }
        } else if let ptr=part.audioBufferList.pointee.mBuffers.mData {
            format = part.format
            audio.append(ptr.assumingMemoryBound(to: UInt8.self),
                         count: Int(part.audioBufferList.pointee.mBuffers.mDataByteSize))
        }
    }
}
DispatchQueue.main.async { receiveNext() }
RunLoop.main.run()
