import XCTest
@testable import XiJianAgent

final class PetSpecTests: XCTestCase {
    func testNameIsRequired() {
        XCTAssertNil(PetSpec.parse(nil))
        XCTAssertNil(PetSpec.parse([:]))
        XCTAssertNil(PetSpec.parse(["name": ""]))
    }

    func testParsesDisplayFields() {
        let spec = PetSpec.parse([
            "name": "林晚",
            "text": "在桌面上陪你",
            "avatar_path": "/tmp/a.png",
            "url": "http://127.0.0.1:18500/",
            "x": 120.5,
            "y": 88.0,
        ])
        XCTAssertEqual(spec?.name, "林晚")
        XCTAssertEqual(spec?.text, "在桌面上陪你")
        XCTAssertEqual(spec?.avatarPath, "/tmp/a.png")
        XCTAssertEqual(spec?.openURL, "http://127.0.0.1:18500/")
        XCTAssertEqual(spec?.x, 120.5)
        XCTAssertEqual(spec?.y, 88.0)
    }

    func testTextDefaultsToEmpty() {
        XCTAssertEqual(PetSpec.parse(["name": "Yuki"])?.text, "")
    }
}
