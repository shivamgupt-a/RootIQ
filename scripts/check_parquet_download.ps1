param([Parameter(Mandatory)][string]$Path)

# Check the header and footer before publishing a download. Python validates the data.
$reader = [IO.BinaryReader]::new([IO.File]::OpenRead($Path))
try {
    $length = $reader.BaseStream.Length
    if ($length -lt 13 -or [Text.Encoding]::ASCII.GetString($reader.ReadBytes(4)) -cne 'PAR1') {
        throw 'Missing Parquet header or incomplete download.'
    }
    [void]$reader.BaseStream.Seek(-8, [IO.SeekOrigin]::End)
    $metadataLength = $reader.ReadUInt32()
    if ($metadataLength -eq 0 -or $metadataLength -gt ($length - 12) -or
        [Text.Encoding]::ASCII.GetString($reader.ReadBytes(4)) -cne 'PAR1') {
        throw 'Invalid Parquet footer or incomplete download.'
    }
} finally {
    $reader.Dispose()
}
