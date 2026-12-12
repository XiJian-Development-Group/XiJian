import XCTest
@testable import XiJianAgent

final class HTTPParserTests: XCTestCase {
    func testParsesSimpleGET() {
        let raw = "GET /healthz HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n"
        let result = HTTPParser.parse(Data(raw.utf8))
        guard case .complete(let request, let consumed) = result else {
            return XCTFail("should parse")
        }
        XCTAssertEqual(request.method, "GET")
        XCTAssertEqual(request.path, "/healthz")
        XCTAssertEqual(request.header("host"), "127.0.0.1")
        XCTAssertEqual(consumed, raw.utf8.count)
    }

    func testParsesQuery() {
        let raw = "GET /v1/agent/screen/windows?on_screen=1&x=%E4%B8%AD HTTP/1.1\r\n\r\n"
        guard case .complete(let request, _) = HTTPParser.parse(Data(raw.utf8)) else {
            return XCTFail("should parse")
        }
        XCTAssertEqual(request.path, "/v1/agent/screen/windows")
        XCTAssertEqual(request.query["on_screen"], "1")
        XCTAssertEqual(request.query["x"], "中")
    }

    func testParsesBodyWithContentLength() {
        let body = #"{"title":"hello"}"#
        let raw = "POST /v1/agent/notify HTTP/1.1\r\nContent-Length: \(body.utf8.count)\r\n\r\n\(body)"
        guard case .complete(let request, _) = HTTPParser.parse(Data(raw.utf8)) else {
            return XCTFail("should parse")
        }
        XCTAssertEqual(request.method, "POST")
        XCTAssertEqual(request.json()?["title"] as? String, "hello")
    }

    func testNeedsMoreWhenBodyIncomplete() {
        let raw = "POST /x HTTP/1.1\r\nContent-Length: 10\r\n\r\nshort"
        if case .needMore = HTTPParser.parse(Data(raw.utf8)) {
            // expected
        } else {
            XCTFail("should ask for more bytes")
        }
    }

    func testNeedsMoreWithoutTerminator() {
        if case .needMore = HTTPParser.parse(Data("GET / HTTP/1.1\r\n".utf8)) {
            // expected
        } else {
            XCTFail("should ask for more bytes")
        }
    }

    func testMalformedRequestLine() {
        if case .malformed = HTTPParser.parse(Data("BOGUS\r\n\r\n".utf8)) {
            // expected
        } else {
            XCTFail("should be malformed")
        }
    }

    func testResponseIncludesContentLength() {
        let response = HTTPResponse.json(["ok": true])
        let text = String(data: response.serialized, encoding: .utf8) ?? ""
        XCTAssertTrue(text.hasPrefix("HTTP/1.1 200 OK\r\n"))
        XCTAssertTrue(text.contains("Content-Length: \(response.body.count)"))
        XCTAssertTrue(text.contains("Connection: close"))
    }
}
