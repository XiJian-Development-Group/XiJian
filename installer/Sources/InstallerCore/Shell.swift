import Foundation

/// 跑一个可执行文件并收集输出。不经过 shell，避免引号与注入问题。
public enum Shell {
    public struct Result {
        public let status: Int32
        public let output: String
    }

    @discardableResult
    public static func run(_ executable: String, _ arguments: [String]) -> Result {
        let process = Process()
        process.executableURL = URL(fileURLWithPath: executable)
        process.arguments = arguments
        let pipe = Pipe()
        process.standardOutput = pipe
        process.standardError = pipe
        do {
            try process.run()
        } catch {
            return Result(status: -1, output: error.localizedDescription)
        }
        let data = pipe.fileHandleForReading.readDataToEndOfFile()
        process.waitUntilExit()
        let text = String(data: data, encoding: .utf8) ?? ""
        return Result(status: process.terminationStatus, output: text)
    }

    /// 简单健康检查：访问 /healthz。
    public static func healthCheck(port: Int, timeout: TimeInterval = 1.0) -> Bool {
        guard let url = URL(string: "http://127.0.0.1:\(port)/healthz") else { return false }
        var request = URLRequest(url: url)
        request.timeoutInterval = timeout
        let semaphore = DispatchSemaphore(value: 0)
        var ok = false
        URLSession.shared.dataTask(with: request) { _, response, _ in
            if let http = response as? HTTPURLResponse, http.statusCode == 200 { ok = true }
            semaphore.signal()
        }.resume()
        _ = semaphore.wait(timeout: .now() + timeout + 0.5)
        return ok
    }

    /// 用 ditto 复制目录或文件（处理大量小文件比 FileManager 快）。
    public static func ditto(_ source: URL, _ destination: URL) -> Bool {
        let result = run("/usr/bin/ditto", [source.path, destination.path])
        return result.status == 0
    }

    public static func readJSON(_ url: URL) -> [String: Any]? {
        guard let data = try? Data(contentsOf: url) else { return nil }
        return try? JSONSerialization.jsonObject(with: data) as? [String: Any]
    }
}
