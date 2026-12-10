import XCTest
import CoreGraphics
@testable import XiJianKit

/// A8 桌宠：模型解码 + 自主移动模型。
final class DesktopPetTests: XCTestCase {

    private let decoder = JSONDecoder()

    // MARK: - 模型

    func testDesktopPetDecodes() throws {
        let json = """
        {"id":"pet_1","character_id":"char_1","name":"小星","can_fly":true,
         "can_interact":false,"spawn_x":120.5,"spawn_y":88.0,"is_active":true}
        """
        let pet = try decoder.decode(DesktopPet.self, from: Data(json.utf8))
        XCTAssertEqual(pet.id, "pet_1")
        XCTAssertEqual(pet.characterID, "char_1")
        XCTAssertTrue(pet.canFly)
        XCTAssertFalse(pet.canInteract)
        XCTAssertEqual(pet.spawnX, 120.5)
        XCTAssertTrue(pet.isActive)
    }

    func testDynamicWallpaperDecodes() throws {
        let json = """
        {"id":"wp_1","character_id":"char_2","world_id":"world_1",
         "can_layout":true,"is_active":true,"env_settings":{"hour":18}}
        """
        let wallpaper = try decoder.decode(DynamicWallpaper.self, from: Data(json.utf8))
        XCTAssertEqual(wallpaper.id, "wp_1")
        XCTAssertEqual(wallpaper.worldID, "world_1")
        XCTAssertTrue(wallpaper.isActive)
        XCTAssertEqual(wallpaper.envSettings?["hour"]?.doubleValue, 18)
    }

    func testPetActionEntryDecodes() throws {
        let json = """
        {"id":"pal_1","pet_id":"pet_1","character_id":"char_1",
         "action_kind":"mouse_click","payload":{"x":10},"created_at":1718000000}
        """
        let entry = try decoder.decode(PetActionEntry.self, from: Data(json.utf8))
        XCTAssertEqual(entry.actionKind, "mouse_click")
        XCTAssertEqual(entry.actionLabel, "点击鼠标")
    }

    // MARK: - 移动模型

    func testWandererStaysInsideBounds() {
        var wanderer = PetWanderer(position: CGPoint(x: 100, y: 100))
        let bounds = CGRect(x: 0, y: 0, width: 400, height: 300)
        var rng = SystemRandomNumberGenerator()
        for _ in 0..<500 {
            let point = wanderer.tick(in: bounds, canFly: true, rng: &rng)
            XCTAssertTrue(point.x >= bounds.minX && point.x <= bounds.maxX
                          && point.y >= bounds.minY && point.y <= bounds.maxY,
                          "越界：\(point)")
        }
    }

    func testWandererBouncesAtRightEdge() {
        var wanderer = PetWanderer(position: CGPoint(x: 395, y: 100),
                                    velocity: CGVector(dx: 20, dy: 0))
        let bounds = CGRect(x: 0, y: 0, width: 400, height: 300)
        var rng = SystemRandomNumberGenerator()
        let point = wanderer.tick(in: bounds, canFly: true, randomJitter: false, rng: &rng)
        XCTAssertLessThanOrEqual(point.x, 400)
        XCTAssertGreaterThanOrEqual(point.x, 0)
        XCTAssertLessThan(wanderer.velocity.dx, 0, "撞右边界后应向左")
    }

    func testNonFlyingPetStaysInLowerHalf() {
        var wanderer = PetWanderer(position: CGPoint(x: 100, y: 280),
                                    velocity: CGVector(dx: 0, dy: -30))
        let bounds = CGRect(x: 0, y: 0, width: 400, height: 300)
        var rng = SystemRandomNumberGenerator()
        for _ in 0..<200 {
            let point = wanderer.tick(in: bounds, canFly: false, rng: &rng)
            XCTAssertGreaterThanOrEqual(point.y, 150, "不会飞的桌宠应留在下半屏")
        }
    }

    func testFlyingPetCanReachUpperHalf() {
        var wanderer = PetWanderer(position: CGPoint(x: 100, y: 200),
                                    velocity: CGVector(dx: 0, dy: -30))
        let bounds = CGRect(x: 0, y: 0, width: 400, height: 300)
        var rng = SystemRandomNumberGenerator()
        var reachedTop = false
        for _ in 0..<200 {
            let point = wanderer.tick(in: bounds, canFly: true, rng: &rng)
            if point.y < 100 { reachedTop = true; break }
        }
        XCTAssertTrue(reachedTop, "会飞的桌宠应能飞到上半屏")
    }
}
