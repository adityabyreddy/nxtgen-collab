from app.runtime.docker_manager import DockerManager


manager = DockerManager()

container = manager.client.containers.create(
    image="alpine:latest",
    command=["sh", "-c", "echo Runtime lifecycle test successful"],
)

print(f"Container created: {container.id}")

container.start()

print("Container started.")

exit_code = manager.wait_for_worker(container)

print(f"Container exit code: {exit_code}")

logs = manager.get_worker_logs(container)

print("Container logs:")
print(logs)

manager.remove_worker(container)

print("Container removed.")