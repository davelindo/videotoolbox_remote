@testable import VTRemotedCore
import XCTest

final class TimebaseAndLatencyTests: XCTestCase {
    func testConcurrentStatsUpdatesAndSnapshots() {
        let stats = LockedClientStats()
        DispatchQueue.concurrentPerform(iterations: 1000) { _ in
            let input = MediaSubmission(stats, frame: true)
            _ = stats.snapshot()
            stats.update { $0.packetsOut += 1; $0.recordOutput(submittedAt: input.started) }
        }
        let result = stats.snapshot()
        XCTAssertEqual(result.framesIn, 1000)
        XCTAssertEqual(result.packetsOut, 1000)
        XCTAssertEqual(result.latency.sampleCount, 1000)
        XCTAssertEqual(result.pending, 0)
    }

    func testSourceGapDoesNotCountAgainstLaterSubmissionBudgets() {
        var stats = ClientStats()
        stats.nominalFPS = 25
        for (start, end): (UInt64, UInt64) in [(0, 40_000_000), (50_000_000, 91_000_000), (600_000_000, 610_000_000)] {
            stats.packetsOut += 1
            stats.recordOutput(submittedAt: start, at: end)
        }
        stats.recordOutput(submittedAt: nil, at: 630_000_000)
        XCTAssertTrue(stats.summary(mode: .encode).contains("over_budget=1"))
        XCTAssertEqual(stats.latency.sampleCount, 3)
    }

    func testPrerollAndReorderedDelivery() {
        let stats = LockedClientStats()
        _ = MediaSubmission(stats, frame: false, at: 0) // discarded preroll
        let earlier = MediaSubmission(stats, frame: false, at: 1_000_000_000)
        let later = MediaSubmission(stats, frame: false, at: 1_002_000_000)
        stats.update {
            $0.packetsOut = 2
            $0.recordOutput(submittedAt: later.started, at: 1_004_000_000)
            $0.recordFlush(at: 1_005_000_000)
            $0.recordOutput(submittedAt: earlier.started, at: 1_014_000_000)
            $0.recordDone(at: 1_016_000_000)
        }
        let result = stats.snapshot()
        XCTAssertEqual(result.peakPending, 2)
        XCTAssertEqual(result.latency.sampleCount, 2)
        XCTAssertEqual(result.latency.averageMilliseconds, 8)
        XCTAssertEqual(result.latency.percentileMilliseconds(0.95), 14)
        let summary = result.summary(mode: .transcode)
        for field in ["first_output_ms=1004.000", "steady_fps=100.000", "max_gap_ms=10.000", "drain_ms=11.000"] {
            XCTAssertTrue(summary.contains(field), summary)
        }
    }

    func testTimebaseTicksRoundTrip() {
        let timebase = Timebase(num: 1, den: 30)
        let ticks = timebase.ticks(from: RationalTime(value: 1, timescale: 30))
        XCTAssertEqual(ticks, 1)
    }

    func testTimebasePreservesLargeNanosecondTimestamps() {
        let timebase = Timebase(num: 1, den: 1_000_000_000)
        let values: [Int64] = [20_000_000_000, -20_000_000_000, Int64.max, Int64.min]
        for value in values {
            XCTAssertEqual(timebase.ticks(from: RationalTime(value: value, timescale: 1_000_000_000)), value)
        }
    }

    func testTimebaseRescalesDifferentRatesAndTruncatesTowardZero() {
        let timebase = Timebase(num: 3, den: 1_000_000_000)
        XCTAssertEqual(timebase.ticks(from: RationalTime(value: 30_000_000_001, timescale: 2_000_000_000)),
                       5_000_000_000)
        XCTAssertEqual(timebase.ticks(from: RationalTime(value: -30_000_000_001, timescale: 2_000_000_000)),
                       -5_000_000_000)
        XCTAssertEqual(Timebase(num: 2, den: 3).ticks(from: RationalTime(value: 7, timescale: 4)), 2)
        XCTAssertEqual(Timebase(num: 2, den: 3).ticks(from: RationalTime(value: -7, timescale: 4)), -2)
    }

    func testTimebaseKeepsWideIntermediateUntilNumeratorDivision() {
        let timebase = Timebase(num: Int.max, den: Int.max)
        let values: [Int64] = [Int64.max, Int64.min, 1, -1, 0]
        for value in values {
            XCTAssertEqual(timebase.ticks(from: RationalTime(value: value, timescale: 1)), value)
        }
    }

    func testTimebaseSaturatesOnlyUnrepresentableFinalResults() {
        let doubled = Timebase(num: 1, den: 2)
        XCTAssertEqual(doubled.ticks(from: RationalTime(value: Int64.max, timescale: 1)), Int64.max)
        XCTAssertEqual(doubled.ticks(from: RationalTime(value: Int64.min, timescale: 1)), Int64.min)
        XCTAssertEqual(doubled.ticks(from: RationalTime(value: Int64.max / 2 + 1, timescale: 1)), Int64.max)
        XCTAssertEqual(doubled.ticks(from: RationalTime(value: Int64.min / 2, timescale: 1)), Int64.min)

        let halved = Timebase(num: 4, den: 2)
        XCTAssertEqual(halved.ticks(from: RationalTime(value: Int64.max, timescale: 1)), Int64.max / 2)
        XCTAssertEqual(halved.ticks(from: RationalTime(value: Int64.min, timescale: 1)), Int64.min / 2)
    }

    func testLatencyTrackerAverageAndMax() {
        var tracker = LatencyTracker()
        tracker.record(submittedAt: 1000, completedAt: 2000)
        XCTAssertEqual(tracker.averageMilliseconds, 0.001)
        XCTAssertEqual(tracker.maxMilliseconds, 0.001)
    }
}
