using System.Reflection;
using System.Runtime.Loader;
using System.Text.Json;
using System.Text.Json.Serialization;

// Only trusted, short-lived console suites which leave no background work can share a process.
while (Console.ReadLine() is { } line)
{
    var result = await Run(line);
    Console.WriteLine(JsonSerializer.Serialize(result));
    Console.Out.Flush();
}

static async Task<Response> Run(string line)
{
    var (input, stdout, stderr) = (Console.In, Console.Out, Console.Error);
    var cwd = Environment.CurrentDirectory;
    using var output = new StringWriter();
    var code = 1;
    try
    {
        Console.SetIn(TextReader.Null);
        Console.SetOut(output);
        Console.SetError(output);
        var request = JsonSerializer.Deserialize<Request>(line);
        if (request is null || !Path.IsPathFullyQualified(request.Target)
            || !File.Exists(request.Target) || request.Args is null || request.Args.Contains(null))
            throw new ArgumentException("Expected an absolute assembly path and string arguments");
        Environment.CurrentDirectory = request.Cwd ?? Path.GetDirectoryName(request.Target)!;
        var context = new SuiteContext(request.Target);
        try
        {
            code = await context.Execute(request);
        }
        finally
        {
            context.Unload();
        }
    }
    catch (Exception error)
    {
        // Report one failed invocation without corrupting the protocol for the next build.
        output.WriteLine(error);
        code = 1;
    }
    finally
    {
        Console.SetIn(input);
        Console.SetOut(stdout);
        Console.SetError(stderr);
        Environment.CurrentDirectory = cwd;
        Environment.ExitCode = 0;
    }
    return new Response(code, output.ToString());
}

record Request(
    [property: JsonPropertyName("target")] string Target,
    [property: JsonPropertyName("args")] string[] Args,
    [property: JsonPropertyName("cwd")] string? Cwd);
record Response(
    [property: JsonPropertyName("code")] int Code,
    [property: JsonPropertyName("output")] string Output);

sealed class SuiteContext(string target) : AssemblyLoadContext(isCollectible: true)
{
    readonly AssemblyDependencyResolver resolver = new(target);

    protected override Assembly? Load(AssemblyName name) =>
        resolver.ResolveAssemblyToPath(name) is { } path ? Read(path) : null;

    // A file-backed mapping may still reference the previous build at the same path.
    Assembly Read(string path)
    {
        using var stream = File.OpenRead(path);
        return LoadFromStream(stream);
    }

    public async Task<int> Execute(Request request)
    {
        using var scope = EnterContextualReflection();
        var main = Read(request.Target).EntryPoint
            ?? throw new InvalidOperationException($"No entry point in {request.Target}");
        var result = main.Invoke(null, main.GetParameters().Length == 0 ? null : [request.Args]);
        if (result is Task task)
        {
            await task;
            if (task is Task<int> status) return status.Result;
        }
        return result is int code ? code : Environment.ExitCode;
    }
}
