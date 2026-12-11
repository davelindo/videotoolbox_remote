#if canImport(VideoToolbox) && canImport(CoreMedia) && canImport(CoreVideo)
    import CoreMedia
    import CoreVideo
    import VideoToolbox
    @testable import VTRemotedCore
    import XCTest

    final class DecoderCallbackTests: XCTestCase {
        private let leadingDrop: VTDecodeInfoFlags = [.frameDropped, .skippedLeadingFrameDropped]

        private func image() throws -> CVPixelBuffer {
            var result: CVPixelBuffer?
            let attributes = [kCVPixelBufferIOSurfacePropertiesKey: [:]] as CFDictionary
            XCTAssertEqual(CVPixelBufferCreate(kCFAllocatorDefault, 96, 64,
                kCVPixelFormatType_420YpCbCr8BiPlanarVideoRange, attributes, &result), kCVReturnSuccess)
            let buffer = try XCTUnwrap(result)
            XCTAssertEqual(CVPixelBufferLockBaseAddress(buffer, []), kCVReturnSuccess)
            for plane in 0..<2 {
                memset(CVPixelBufferGetBaseAddressOfPlane(buffer, plane)!, plane == 0 ? 16 : 128,
                       CVPixelBufferGetBytesPerRowOfPlane(buffer, plane) * CVPixelBufferGetHeightOfPlane(buffer, plane))
            }
            CVPixelBufferUnlockBaseAddress(buffer, [])
            return buffer
        }

        func testSideDataTranslationPreservesCompatiblePayloads() {
            typealias Codec = VideoToolboxCodecSession
            let frameTypes: [UInt32] = [1, 2, 6, 7, 11, 14, 15, 16, 17, 26, 20, 23, 24, 25]
            let frames = frameTypes.map { Codec.WireSideData(type: $0, data: Data([UInt8($0)])) }
            let packets = Codec.translateSideData(frames, using: Codec.frameToPacketSideData)
            XCTAssertEqual(packets.map(\.type), [23, 6, 5, 26, 20, 22, 28, 30, 31, 35])
            let restored = Codec.translateSideData(packets, using: Codec.packetToFrameSideData)
            XCTAssertEqual(restored.map(\.type), Array(frameTypes.prefix(10)))
            XCTAssertEqual(restored.map(\.data), frames.prefix(10).map(\.data))
        }

        private func configure(_ session: VideoToolboxCodecSession, mode: String) throws {
            // VPS/SPS/PPS from a synthetic 96x64 HEVC stream with open GOPs.
            let extra = try XCTUnwrap(Data(base64Encoded:
                "AAAAAUABDAH//wFgAAADAJAAAAMAAAMAHpWUCQAAAAFCAQEBYAAAAwCQAAADAAADAB6gMIEFllZUpMLwFoCAAAADAIAAAAYEAAAAAUQBwHPBiQ=="))
            let request = ConfigureRequest(width: 96, height: 64, pixelFormat: VTRPixelFormat.nv12,
                timebase: Timebase(num: 1, den: 90000), frameRate: (num: 30, den: 1),
                options: ["mode": mode, "out_codec": "h264", "allow_sw": "1",
                          "decode_async": "0", "decode_reorder_depth": "0", "max_b_frames": "0"],
                extradata: extra)
            _ = try session.configure(SessionConfiguration(codec: .hevc, request: request))
        }

        func testTwelveInFlightMarkersFollowTheirOwnCallback() throws {
            let buffer = try image()
            for paired in [false, true] {
                let stats = LockedClientStats()
                var markers: [UInt8] = []
                let session = VideoToolboxCodecSession { type, chunks, input in
                    XCTAssertEqual(type, .frame)
                    let marker = try XCTUnwrap(chunks.last?.last)
                    XCTAssertEqual(input?.started, UInt64(marker))
                    markers.append(marker)
                }
                defer { session.shutdown() }
                try configure(session, mode: "decode")
                var callbacks = (0..<12).map { index in
                    session.decodeHandler(submission: MediaSubmission(stats, frame: false, at: UInt64(index)),
                                          sideData: [.init(type: 23, data: Data([252, 128, UInt8(index)]))])
                }
                XCTAssertEqual(stats.snapshot().pending, 12)
                for index in callbacks.indices {
                    let pts = CMTime(value: Int64(paired ? index / 2 : index), timescale: 30)
                    callbacks[index](noErr, [], buffer, pts, CMTime(value: 1, timescale: 30))
                }
                callbacks.removeAll()
                try session.flush()
                XCTAssertEqual(markers, Array(UInt8(0)..<12))
                XCTAssertEqual(stats.snapshot().pending, 0)
            }
        }

        func testLeadingDropsDiscardOnlyTheirSideDataAndContinueOutput() throws {
            for mode in ["decode", "transcode"] {
                var sent: [(VTRMessageType, Data)] = []
                let stats = LockedClientStats()
                let session = VideoToolboxCodecSession { type, chunks, input in
                    XCTAssertEqual(input?.started, 42)
                    sent.append((type, chunks.reduce(into: Data()) { $0.append($1) }))
                }
                defer { session.shutdown() }
                try configure(session, mode: mode)
                let omitted = Data(repeating: 0xD3, count: 32)
                let retained = Data(repeating: 0x7B, count: 32)
                // Submit the retained picture first. Both leading callbacks arrive
                // before it, with exactly the same presentation timestamp.
                let picture = session.decodeHandler(submission: MediaSubmission(stats, frame: false, at: 42),
                                                    sideData: [.init(type: 28, data: retained)])
                let first = session.decodeHandler(submission: MediaSubmission(stats, frame: false),
                                                  sideData: [.init(type: 28, data: omitted)])
                let second = session.decodeHandler(submission: MediaSubmission(stats, frame: false),
                                                   sideData: [.init(type: 28, data: omitted)])
                let pts = CMTime(value: 2, timescale: 30)
                second(kVTVideoDecoderReferenceMissingErr, leadingDrop, nil, pts, .invalid)
                first(noErr, leadingDrop.union(.asynchronous), nil, pts, .invalid)
                XCTAssertTrue(sent.isEmpty, mode)
                picture(noErr, [], try image(), pts, CMTime(value: 1, timescale: 30))
                try session.flush()
                XCTAssertEqual(sent.count, 1, mode)
                XCTAssertEqual(sent.first?.0, mode == "decode" ? .frame : .packet, mode)
                let body = try XCTUnwrap(sent.first?.1)
                var expected = ByteWriter()
                expected.write(UInt8(1))
                expected.writeBE(UInt32(mode == "decode" ? 15 : 28))
                expected.writeBE(UInt32(retained.count))
                expected.write(retained)
                XCTAssertEqual(Data(body.suffix(expected.data.count)), expected.data, mode)
                XCTAssertNil(body.range(of: omitted), mode)
            }
        }

        func testUnexpectedCallbacksRemainTerminal() throws {
            let buffer = try image()
            let cases: [(OSStatus, VTDecodeInfoFlags, CVImageBuffer?)] = [
                (noErr, [], nil),
                (noErr, .frameDropped, nil),
                (noErr, .skippedLeadingFrameDropped, nil),
                (noErr, leadingDrop, buffer),
                (noErr, leadingDrop.union(.imageBufferModifiable), nil),
                (kVTVideoDecoderReferenceMissingErr, [], nil),
                (kVTVideoDecoderReferenceMissingErr, .frameDropped, nil),
                (kVTVideoDecoderBadDataErr, leadingDrop, nil),
                (kVTVideoDecoderBadDataErr, [], buffer)
            ]
            for (status, flags, image) in cases {
                var sent: [VTRMessageType] = []
                let session = VideoToolboxCodecSession { type, _, _ in sent.append(type) }
                let input = MediaSubmission(LockedClientStats(), frame: false)
                let callback = session.decodeHandler(submission: input, sideData: [])
                callback(status, flags, image, .zero, .invalid)
                XCTAssertEqual(sent, [.error], "status=\(status) flags=\(flags.rawValue)")
                XCTAssertThrowsError(try session.flush())
                callback(kVTVideoDecoderReferenceMissingErr, leadingDrop, nil, .zero, .invalid)
                XCTAssertThrowsError(try session.flush(), "a drop must not clear an earlier failure")
            }
        }
    }
#endif
